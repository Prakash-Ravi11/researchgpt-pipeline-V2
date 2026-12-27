"""Attach test classification and double usage to executed JUnit evidence."""
import pytest


def pytest_collection_modifyitems(items):
    for item in items:
        module = item.path.stem
        if not any(item.get_closest_marker(m) for m in ("contract", "unit", "integration", "e2e")):
            marker = "integration" if module == "test_pdf_table_cells" else "unit"
            item.add_marker(getattr(pytest.mark, marker))
        category = next(m.upper() for m in ("contract", "unit", "integration", "e2e") if item.get_closest_marker(m))
        # This records deterministic doubles/monkeypatches as mocks even when
        # the rest of the pipeline uses real parsing or Chroma modules.
        names_with_doubles = {
            "test_block_text_stream_is_unchanged", "test_end_to_end_claim_binds_and_gate_returns_it",
            "test_jats_and_chroma_round_trip_and_connected_verification",
            "test_missing_full_text_is_distinct_from_failed_extraction",
            "test_project_collection_and_paper_replacement_are_isolated",
            "test_source_identity_change_is_a_failure_on_the_requested_paper",
            "test_five_query_baseline_preserves_executable_parameters",
            "test_real_bm25_fusion_preserves_identity_and_duplicate_prefixes",
            "test_embedding_owner_releases_before_llm_extraction", "test_failed_indexing_releases_owned_model",
            "test_raw_incomplete_model_response_is_observable",
            "test_optional_profiles_complete_fixture_api_flow",
            "test_linked_table_keeps_native_text_offsets_and_grid_status",
            "test_accuracy_backend_exposes_bundle_and_verified_source_refs",
            "test_completed_structure_survives_model_timeout",
        }
        mocked = module == "test_api" or (module == "test_clients_and_dispatch" and "dispatch" not in item.name)
        mocked = mocked or item.originalname in names_with_doubles
        mocked = mocked or "monkeypatch" in item.fixturenames
        item.user_properties.extend([("classification", category), ("mocks_or_doubles", str(bool(mocked)))])


@pytest.fixture(autouse=True)
def _isolated_job_db(tmp_path_factory):
    # Apps created without job_db would otherwise open data/jobs.sqlite3 in
    # the working tree. Set the variable directly rather than through
    # monkeypatch, so the mock classification above is unaffected.
    import os
    previous = os.environ.get("RGPT_JOB_DB")
    os.environ["RGPT_JOB_DB"] = str(tmp_path_factory.mktemp("jobs") / "jobs.sqlite3")
    yield
    if previous is None:
        os.environ.pop("RGPT_JOB_DB", None)
    else:
        os.environ["RGPT_JOB_DB"] = previous
