-- Inputs: one row per station and collection time in snapshots;
-- analysis_times, decision_times, focus_stations, context_stations, neighbors
-- and run_settings are prepared by analytics.py. All times are Unix UTC seconds.

CREATE TEMP TABLE observed_status AS
SELECT
    s.observed_at,
    s.station_id,
    s.reported_at,
    CASE
        WHEN s.reported_at BETWEEN s.observed_at - cfg.stale_seconds
                               AND s.observed_at + cfg.clock_skew_seconds
            AND s.is_installed IN (0, 1) AND s.is_renting IN (0, 1)
            AND (s.is_installed = 0 OR s.is_renting = 0 OR s.bikes >= 0)
        THEN 1 ELSE 0
    END AS fresh,
    CASE
        WHEN s.is_installed = 1 AND s.is_renting = 1 AND s.bikes >= 0
        AND s.reported_at BETWEEN s.observed_at - cfg.stale_seconds
                              AND s.observed_at + cfg.clock_skew_seconds
        THEN s.bikes
    END AS bikes
FROM analysis_times AS t
JOIN snapshots AS s USING (observed_at)
JOIN context_stations AS c USING (station_id)
CROSS JOIN run_settings AS cfg;

CREATE UNIQUE INDEX observed_status_key ON observed_status (observed_at, station_id);

-- A fresh, explicitly closed neighbor is known unavailable.
-- Missing or stale neighbor statuses remain unknown.
CREATE TEMP TABLE nearby_supply AS
SELECT
    t.observed_at,
    n.station_id,
    COUNT(*) AS neighbors_mapped,
    COUNT(*) FILTER (WHERE s.fresh = 1) AS neighbors_observed,
    COUNT(*) FILTER (WHERE s.bikes > 0) AS alternatives
FROM analysis_times AS t
CROSS JOIN neighbors AS n
LEFT JOIN observed_status AS s
    ON s.observed_at = t.observed_at AND s.station_id = n.neighbor_id
GROUP BY t.observed_at, n.station_id;

CREATE UNIQUE INDEX nearby_supply_key ON nearby_supply (observed_at, station_id);

-- The complete station-by-retrieval grid keeps gaps observable as NULL.
CREATE TEMP TABLE station_mart AS
WITH status_history AS (
    SELECT
        t.observed_at,
        f.station_id,
        s.bikes,
        LAG(t.observed_at) OVER history AS previous_at,
        LAG(s.bikes) OVER history AS previous_bikes
    FROM analysis_times AS t
    CROSS JOIN focus_stations AS f
    LEFT JOIN observed_status AS s USING (observed_at, station_id)
    WINDOW history AS (PARTITION BY f.station_id ORDER BY t.observed_at)
)
SELECT
    h.observed_at,
    h.station_id,
    h.bikes,
    h.previous_at,
    h.previous_bikes,
    CASE
        WHEN h.bikes IS NOT NULL AND h.previous_bikes IS NOT NULL
            AND h.observed_at - h.previous_at <= cfg.max_gap_seconds
        THEN ROUND(MAX(0, (h.previous_bikes - h.bikes) * 900.0 /
            (h.observed_at - h.previous_at)), 2)
        ELSE 0
    END AS drop_per_15,
    COALESCE(n.alternatives, 0) AS alternatives,
    COALESCE(n.neighbors_mapped, 0) - COALESCE(n.neighbors_observed, 0)
        AS unknown_neighbors
FROM status_history AS h
LEFT JOIN nearby_supply AS n USING (observed_at, station_id)
CROSS JOIN run_settings AS cfg;

CREATE UNIQUE INDEX station_mart_time_key ON station_mart (observed_at, station_id);
CREATE INDEX station_mart_station_key ON station_mart (station_id, observed_at);

-- Candidate lists use current or lagged values only.
-- Unknown neighbors receive the same capped penalty as observed alternatives,
-- so missing observations cannot silently raise a station's priority.
CREATE TEMP TABLE selected_alerts AS
WITH scores AS (
    SELECT
        m.*,
        MAX(0, m.bikes - 2 * m.drop_per_15) +
            1.25 * MIN(3, m.alternatives + m.unknown_neighbors) AS priority_score
    FROM station_mart AS m
    JOIN decision_times AS d USING (observed_at)
    WHERE m.bikes > 0
),
ranked AS (
    SELECT
        *,
        ROW_NUMBER() OVER (
            PARTITION BY observed_at ORDER BY bikes, station_id
        ) AS baseline_rank,
        ROW_NUMBER() OVER (
            PARTITION BY observed_at
            ORDER BY priority_score, bikes, drop_per_15 DESC, station_id
        ) AS priority_rank
    FROM scores
)
SELECT observed_at, station_id, bikes, drop_per_15, alternatives, unknown_neighbors,
       CAST(bikes AS REAL) AS score, baseline_rank AS rank, 'baseline' AS rule
FROM ranked
WHERE baseline_rank <= (SELECT budget FROM run_settings)
UNION ALL
SELECT observed_at, station_id, bikes, drop_per_15, alternatives, unknown_neighbors,
       priority_score AS score, priority_rank AS rank, 'priority' AS rule
FROM ranked
WHERE priority_rank <= (SELECT budget FROM run_settings);

CREATE UNIQUE INDEX selected_alerts_key ON selected_alerts (rule, station_id, observed_at);

-- Only alertable starts enter recall: a valid positive stock was visible in at
-- least one replay decision in the preceding horizon. Multi-snapshot zero runs
-- are counted once. An empty station that never showed a recent valid positive
-- reading has no identifiable onset here.
CREATE TEMP TABLE depletion_episodes AS
SELECT
    m.observed_at,
    m.station_id,
    MIN(m.previous_at, previous.reported_at) AS previous_ts,
    CASE WHEN m.unknown_neighbors = 0 AND m.alternatives = 0 THEN 1 ELSE 0 END
        AS isolated,
    CASE WHEN m.unknown_neighbors > 0 AND m.alternatives = 0 THEN 1 ELSE 0 END
        AS isolation_unknown
FROM station_mart AS m
JOIN observed_status AS previous
    ON previous.station_id = m.station_id AND previous.observed_at = m.previous_at
CROSS JOIN run_settings AS cfg
WHERE m.bikes = 0
    AND m.previous_bikes > 0
    AND m.observed_at - m.previous_at <= cfg.max_gap_seconds
    AND EXISTS (
        SELECT 1
        FROM station_mart AS prior
        JOIN decision_times AS d USING (observed_at)
        WHERE prior.station_id = m.station_id
            AND prior.observed_at >= m.observed_at - cfg.horizon_seconds
            AND prior.observed_at < m.observed_at
            AND prior.bikes > 0
    );

CREATE UNIQUE INDEX depletion_episodes_key
    ON depletion_episodes (station_id, observed_at);

-- Keep outcome observations separate from the features used by the policy.
-- An observed onset is a known positive even if the remaining window is incomplete.
-- A negative requires feed coverage and an observable station throughout the window.
CREATE TEMP VIEW candidate_outcomes AS
SELECT
    m.observed_at,
    m.station_id,
    (
        SELECT MIN(e.observed_at) FROM depletion_episodes AS e
        WHERE e.station_id = m.station_id
            AND e.observed_at > m.observed_at
            AND e.observed_at <= m.observed_at + cfg.horizon_seconds
    ) AS event_ts,
    d.replay_through IS NULL OR EXISTS (
        SELECT 1 FROM station_mart AS f
        WHERE f.station_id = m.station_id
            AND f.observed_at > m.observed_at
            AND f.observed_at <= d.replay_through
            AND f.bikes IS NULL
    ) AS outcome_unknown
FROM station_mart AS m
JOIN decision_times AS d USING (observed_at)
CROSS JOIN run_settings AS cfg
WHERE m.bikes > 0;

CREATE TEMP TABLE verified_alerts AS
SELECT
    a.*,
    CASE
        WHEN o.event_ts IS NOT NULL THEN 1
        WHEN o.outcome_unknown THEN NULL
        ELSE 0
    END AS hit
FROM selected_alerts AS a
JOIN candidate_outcomes AS o USING (observed_at, station_id);
