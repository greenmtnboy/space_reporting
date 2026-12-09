"""Unit tests for propulsion feed helpers in publish_website.py."""

from __future__ import annotations

import duckdb

from publish_website import query_engine_units_flown, query_rocket_stages


def _seed_propulsion_db() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    con.execute("""
        CREATE TABLE launch (
            id VARCHAR,
            vehicle_name VARCHAR,
            vehicle_variant VARCHAR,
            _launch_code VARCHAR
        );
        CREATE TABLE lvs_info (
            name VARCHAR,
            variant VARCHAR,
            stage_no VARCHAR,
            stage_name VARCHAR,
            multiplicity INT,
            dummy VARCHAR
        );
        CREATE TABLE stages (
            name VARCHAR,
            engine_name VARCHAR,
            engine_count INT,
            thrust DOUBLE,
            length DOUBLE,
            diameter DOUBLE,
            duration DOUBLE
        );
    """)
    con.execute("""
        INSERT INTO stages VALUES
            ('Saturn S-IC', 'F-1', 5, 33500.0, 42.1, 10.06, 165.0),
            ('ET', 'SSME', 3, 6300.0, 47.0, 8.4, 516.0),
            ('SRM', 'SRM', 1, 11790.0, 45.5, 3.77, 124.0),
            ('Dummy Fairing', 'F-1', 99, 0.0, 0.0, 0.0, 0.0);

        INSERT INTO lvs_info VALUES
            ('Saturn V', '-', '1', 'Saturn S-IC', 1, '-'),
            ('Saturn V', '-', 'C', 'Dummy Fairing', 1, 'D'),
            ('Space Shuttle', '-', '0', 'SRM', 2, '-'),
            ('Space Shuttle', '-', '1', 'ET', 1, '-');

        INSERT INTO launch VALUES
            ('1967-113', 'Saturn V', '-', 'OS'),
            ('1969-059', 'Saturn V', '-', 'DS'),
            ('1969-999', 'Saturn V', '-', 'S'),
            ('1981-034', 'Space Shuttle', '-', 'OS'),
            ('1986-019', 'Space Shuttle', '-', 'OF');
    """)
    return con


def test_query_rocket_stages_includes_burn_duration_and_excludes_dummy() -> None:
    con = _seed_propulsion_db()
    stages = query_rocket_stages(con)

    saturn = stages["Saturn V"]
    assert len(saturn) == 1
    assert saturn[0]["stage_name"] == "Saturn S-IC"
    assert saturn[0]["engine_count"] == 5
    assert saturn[0]["burn_duration_s"] == 165.0

    shuttle = {s["stage_name"]: s for s in stages["Space Shuttle"]}
    assert shuttle["ET"]["burn_duration_s"] == 516.0
    assert shuttle["SRM"]["multiplicity"] == 2
    assert shuttle["SRM"]["burn_duration_s"] == 124.0


def test_query_engine_units_flown_counts_multiplicity_and_skips_suborbital() -> None:
    con = _seed_propulsion_db()
    flown = query_engine_units_flown(con)

    # 2 orbital/deep-space Saturn V flights (suborbital 'S' excluded) * 5 F-1s = 10
    assert flown["F-1"] == 10
    # 2 Space Shuttle flights * 3 SSMEs = 6; 2 flights * 2 boosters * 1 SRM = 4
    assert flown["SSME"] == 6
    assert flown["SRM"] == 4
