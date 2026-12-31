"""Run focused, offline CI tests for the changed code.

The full suite is a local/manual activity: PR checks should not boot Ollama,
GPU models, external APIs, or every unrelated subsystem. Select changed tests,
add the repository's cheap static invariants, and compile production Python.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TESTS = ROOT / "tools" / "tests"
BASELINE = (
    TESTS / "unit" / "test_suite_hygiene.py",
    TESTS / "unit" / "test_chat_model_calls.py",
    TESTS / "unit" / "test_no_shadowed_imports.py",
    TESTS / "unit" / "test_no_undefined_globals.py",
)

# Modules whose tests are intentionally named by behavior rather than filename.
RELATED_TESTS = {
    **{f"finetune/{name}": ("tools/tests/unit/test_finetune_dataset.py",)
       for name in ("kaia_quality.py", "01f_check_dataset.py", "05c_evaluate_persona.py")},
    # Loaded by path in the tests (they are scripts), so no import links them.
    "finetune/01_convert_logs.py": ("tools/tests/unit/test_finetune_dataset.py",
                                    "tools/tests/unit/test_finetune_serving.py"),
    **{f"finetune/{name}": ("tools/tests/unit/test_finetune_serving.py",)
       for name in ("serving.py", "01h_serving_prompts.py", "03b_train_serving.py")},
    "finetune/Modelfile": ("tools/tests/unit/test_finetune_dataset.py", "tools/tests/unit/test_finetune_serving.py"),
    # They run on the Pi; the test loads one by path and runs the other.
    **{f"tools/lab/{name}": ("tools/tests/unit/test_kaia_lab.py",) for name in ("lab_run.py", "setup_node.sh")},
    **{f"tools/farm/{name}": ("tools/tests/unit/test_kaia_farm.py",)
       for name in ("farm_run.py", "setup_node.sh", "check.py")},
    "tools/maintenance/dated_copies.py": ("tools/tests/unit/test_dated_copies.py",),
    # A shell script, run by the test in a scratch tree.
    "scripts/run_finetune.sh": ("tools/tests/unit/test_finetune_runner.py",),
    "tools/maintenance/replay_turns.py": ("tools/tests/unit/test_replay_turns.py",
                                          "tools/tests/unit/test_finetune_serving.py"),
    ".github/scripts/run_ci_tests.py": (
        "tools/tests/unit/test_ci_test_selection.py",
        "tools/tests/unit/test_ci_high_fan_in_coverage.py",
    ),
    # The rule every feature's handler relies on, checked end to end by one file.
    "utils/infrastructure/logging/swallowed.py": ("tools/tests/unit/test_swallowed.py",),
    "utils/infrastructure/logging/kaia_logger.py": ("tools/tests/unit/test_swallowed.py",),
    **{name: ("tools/tests/unit/test_config_options.py",)
       for name in ("config/default_config.yaml", "utils/infrastructure/system/yaml_config.py")},
    "utils/infrastructure/monitoring/stats_poller.py": ("tools/tests/unit/test_stats_poller.py",),
    "utils/core/ingress.py": ("tools/tests/unit/test_ingress_now.py",),
    # Loaded by path in the test (it is a tool), so no import links the two.
    "tools/maintenance/voice_check.py": ("tools/tests/unit/test_voice_checks.py",),
    # Runs the logger in a child process, so no import links the two.
    "utils/infrastructure/logging/unified_logging.py": ("tools/tests/unit/test_logger_flush_at_exit.py",),
    **{name: ("tools/tests/unit/test_requirements_lock.py", "tools/tests/unit/test_voice_dependency_specs.py")
       for name in ("requirements.txt", "requirements.lock")},
    "utils/core/response_filter.py": (
        "tools/tests/unit/test_response_filters.py",
        "tools/tests/unit/test_ellipsis_salvage.py",
    ),
    "utils/core/kaia_rag_retriever.py": (
        "tools/tests/unit/test_fast_vector_query.py",
        "tools/tests/unit/test_rag_retrieval_method_scope.py",
    ),
    "utils/core/kaia_rag_indexer.py": ("tools/tests/unit/test_rag_index_hygiene.py", "tools/tests/unit/test_rag_persistence_concurrency.py", "tools/tests/unit/test_rag_persistence_safety.py", "tools/tests/unit/test_kaia_home.py"),
    "utils/core/rag_executor.py": ("tools/tests/unit/test_rag_executor_lifecycle.py",),
    "utils/core/rag_persistence_lock.py": ("tools/tests/unit/test_rag_persistence_concurrency.py",),
    "utils/core/kaia_proactive.py": ("tools/tests/unit/test_proactive_dedup.py", "tools/tests/unit/test_kaia_day.py"),
    "utils/core/unprompted.py": ("tools/tests/unit/test_kaia_letter.py",),
    "utils/core/memory_anchors.py": ("tools/tests/unit/test_kaia_episodes.py",),
    "utils/infrastructure/system/kaia_sysmon.py": (
        "tools/tests/unit/test_sysmon_subprocess_lifecycle.py",
    ),
    "utils/ttrpg/rpg_social_handler.py": (
        "tools/tests/unit/ttrpg/test_world_event_async_io.py",
    ),
    "utils/ttrpg/broadcast.py": (
        "tools/tests/unit/ttrpg/test_world_event_async_io.py",
    ),
    "utils/infrastructure/system/bot_state.py": (
        "tools/tests/unit/test_bot_state_save.py",
        "tools/tests/unit/test_channel_memory_scaffolding.py",
        "tools/tests/unit/test_dm_privacy.py",
        "tools/tests/unit/test_monologue_observation.py",
        "tools/tests/unit/test_channel_memory_lifecycle.py",
    ),
    "utils/core/kaia_art_intent.py": ("tools/tests/unit/test_art_intent.py",),
    "utils/infrastructure/monitoring/async_lock_metrics.py": ("tools/tests/unit/test_async_lock_metrics.py",),
    "utils/ttrpg/session_manager.py": (
        "tools/tests/unit/test_async_lock_metrics.py",
        "tools/tests/unit/ttrpg/test_rpg_serialization.py",
    ),
    "utils/ttrpg/character_manager.py": ("tools/tests/unit/test_async_lock_metrics.py",),
    "utils/commands/sysmon_handler.py": ("tools/tests/unit/test_async_lock_metrics.py",),
    "utils/core/background_tasks.py": (
        "tools/tests/unit/test_dawn_and_noon.py",
        "tools/tests/unit/test_daily_clock.py",
        "tools/tests/unit/test_rag_refresh_callers.py",
        "tools/tests/unit/test_kaia_surroundings.py",
        "tools/tests/unit/test_kaia_letter.py",
        "tools/tests/unit/test_news_manager.py",
        "tools/tests/unit/test_monologue_observation.py",
        "tools/tests/unit/test_news_followup_retry.py",
        "tools/tests/unit/test_background_task_processes.py",
        "tools/tests/unit/ttrpg/test_world_event_async_io.py",
    ),
    "utils/commands/download_handler.py": ("tools/tests/unit/test_download_sidecar.py",),
    "utils/commands/youtube_handler.py": ("tools/tests/unit/test_youtube_handler_limits.py",),
    "tools/maintenance/youtube_to_kb_md.py": ("tools/tests/unit/test_youtube_handler_limits.py",),
    "utils/commands/audit_handler.py": ("tools/tests/unit/test_rag_executor_lifecycle.py",),
    "utils/commands/news_handler.py": ("tools/tests/unit/test_command_boxes.py",),
    "tools/maintenance/process_ingress.py": ("tools/tests/unit/test_ingress_now.py",
                                             "tools/tests/unit/test_corpus_ingress.py"),
    # Imported inside the tests, so discovery does not see them.
    **{f"tools/maintenance/{name}.py": ("tools/tests/unit/test_user_log_structure.py",)
       for name in ("compact_user_logs", "rollup_user_logs")},
    **{f"tools/maintenance/{name}.py": ("tools/tests/unit/test_dream_curation.py",)
       for name in ("consolidate_dreams", "triage_dreams")},
    "finetune/04b_merge_gemma4.py": ("tools/tests/unit/test_finetune_serving.py",),
    "utils/commands/registry.py": ("tools/tests/unit/test_command_boxes.py",),
    # Imported there under the name it used to have.
    "utils/core/context_optimizer.py": ("tools/tests/unit/test_intelligence.py",),
    "tools/maintenance/scrape_tech_news.py": ("tools/tests/unit/test_news_manager.py",),
    "tools/maintenance/update_kaia_news.py": ("tools/tests/unit/test_news_brief.py",),
    "utils/commands/reindex_handler.py": (
        "tools/tests/unit/test_rag_refresh_callers.py",
        "tools/tests/unit/test_rag_persistence_concurrency.py",
    ),
    "tools/maintenance/reindex_rag.py": (
        "tools/tests/unit/test_rag_refresh_callers.py",
        "tools/tests/unit/test_rag_persistence_concurrency.py",
    ),
    "Kaiacord.py": ("tools/tests/unit/test_rag_refresh_callers.py",),
    "utils/core/kaia_rag_query.py": (
        "tools/tests/unit/test_rag_index_hygiene.py",
        "tools/tests/unit/test_rag_identity_scoping.py",
        "tools/tests/unit/test_rag_retrieval_metadata.py",
        "tools/tests/unit/test_rag_persistence_concurrency.py",
        "tools/tests/unit/test_rag_retrieval_method_scope.py",
        "tools/tests/unit/test_rag_executor_lifecycle.py",
    ),
    "utils/core/kaia_rag_persistence.py": (
        "tools/tests/unit/test_telemetry_honesty.py",
        "tools/tests/unit/test_rag_persistence_concurrency.py",
        "tools/tests/unit/test_rag_executor_lifecycle.py",
        "tools/tests/unit/test_user_log_atomic_append.py",
    ),
    "utils/infrastructure/system/dashboard_manager.py": (
        "tools/tests/unit/test_shutdown_prelude.py",
    ),
    "utils/infrastructure/system/shutdown_fixed.py": (
        "tools/tests/unit/test_telemetry_honesty.py",
        "tools/tests/unit/test_async_task_registry.py",
        "tools/tests/unit/test_shutdown_prelude.py",
        "tools/tests/unit/test_bot_state_save.py",
    ),
    "utils/infrastructure/monitoring/async_task_registry.py": ("tools/tests/unit/test_async_task_registry.py",),
    "utils/core/context_enricher.py": (
        "tools/tests/unit/test_context_enricher_files.py",
        "tools/tests/unit/test_context_enricher_links.py",
        "tools/tests/unit/test_link_readers.py",
        "tools/tests/unit/test_html_worker.py",
        "tools/tests/unit/test_enrich_process_lifecycle.py",
    ),
    "utils/core/message_processor.py": (
        "tools/tests/unit/test_channel_memory_scaffolding.py",
        "tools/tests/unit/test_kaia_letter.py",
        "tools/tests/unit/test_reactions_and_logging.py",
        "tools/tests/unit/test_code_blocks.py",
        "tools/tests/unit/test_speaker_heuristics.py",
        "tools/tests/unit/test_dm_privacy.py",
        "tools/tests/unit/test_dm_trigger.py",
        "tools/tests/unit/test_command_gate_and_download_limits.py",
        "tools/tests/unit/test_vision_fetch_security.py",
        "tools/tests/unit/test_rag_retrieval_metadata.py",
        "tools/tests/unit/test_channel_memory_lifecycle.py",
        "tools/tests/unit/test_answered_line.py",
    ),
    "utils/core/sanitizer.py": (
        "tools/tests/unit/test_answered_line.py",
        "tools/tests/unit/test_context_enricher_files.py",
        "tools/tests/unit/test_sanitize_cap.py",
        "tools/tests/unit/test_channel_memory_scaffolding.py",
        "tools/tests/unit/test_reactions_and_logging.py",
    ),
    "utils/news/kaia_news.py": (
        "tools/tests/unit/test_news_manager.py",
        "tools/tests/unit/test_news_retrieval.py",
        "tools/tests/unit/test_news_and_short_queries.py",
    ),
    "utils/social/kaia_twitter.py": (
        "tools/tests/unit/test_kaia_twitter.py",
        "tools/tests/unit/test_x_auth_recovery.py",
    ),
    "utils/audio/strudel_source.py": (
        "tools/tests/unit/test_strudel_source_restart.py",
        "tools/tests/unit/test_strudel_music.py",
        "tools/tests/unit/test_strudel_session_lifecycle.py",
    ),
    "utils/audio/audio_identity.py": (
        "tools/tests/unit/test_audio_identity.py",
        "tools/tests/unit/test_audio_cache_identity.py",
    ),
    "utils/audio/records.py": (
        "tools/tests/unit/test_records_startup_cleanup.py",
        "tools/tests/unit/test_dj_dashboard.py",
        "tools/tests/unit/test_records.py",
        "tools/tests/unit/test_records_session_listener_intent.py",
        "tools/tests/unit/test_dj_skills.py",
        "tools/tests/unit/test_dj_fx.py",
    ),
    "utils/audio/record_cues.py": (
        "tools/tests/unit/test_record_cues.py",
    ),
    "utils/audio/dj_skills.py": (
        "tools/tests/unit/test_dj_skills.py",
        "tools/tests/unit/test_records.py",
    ),
    "utils/audio/records_intent.py": (
        "tools/tests/unit/test_records_intent.py",
        "tools/tests/unit/test_records_session_listener_intent.py",
    ),
    "utils/audio/library.py": (
        "tools/tests/unit/test_audio_identity.py",
        "tools/tests/unit/test_audio_cache_identity.py",
        "tools/tests/unit/test_records.py",
        "tools/tests/unit/test_setlist.py",
    ),
    "utils/audio/songmap.py": (
        "tools/tests/unit/test_songmap.py",
        "tools/tests/unit/test_audio_cache_identity.py",
    ),
    "utils/audio/stems.py": ("tools/tests/unit/test_stems.py", "tools/tests/unit/test_records.py"),
    "tools/maintenance/record_stems.py": (
        "tools/tests/unit/test_record_stems_tool.py",
        "tools/tests/unit/test_relocate_records.py",
    ),
    "utils/audio/mixcheck.py": (
        "tools/tests/unit/test_mixcheck.py",
        "tools/tests/unit/test_audio_cache_identity.py",
    ),
    "utils/audio/steadygrid.py": ("tools/tests/unit/test_steadygrid.py", "tools/tests/unit/test_records.py"),
    "utils/audio/beatgrid.py": (
        "tools/tests/unit/test_records.py",
        "tools/tests/unit/test_steadygrid.py",
        "tools/tests/unit/test_audio_cache_identity.py",
    ),
    "utils/audio/setlist.py": (
        "tools/tests/unit/test_setlist.py",
        "tools/tests/unit/test_mixcheck.py",
        "tools/tests/unit/test_audio_cache_identity.py",
    ),
    "assets/dj/index.html": ("tools/tests/unit/test_dj_dashboard.py", "tools/tests/unit/test_page_scripts.py"),
    "assets/rx/index.html": ("tools/tests/unit/test_rx_dashboard.py", "tools/tests/unit/test_page_scripts.py"),
    "assets/admin/index.html": ("tools/tests/unit/test_admin_dashboard.py",),
    "assets/admin/app.js": ("tools/tests/unit/test_admin_dashboard.py", "tools/tests/unit/test_page_scripts.py"),
    "utils/audio/dj_dashboard.py": (
        "tools/tests/unit/test_dj_dashboard.py",
        "tools/tests/unit/test_records.py",
        "tools/tests/unit/test_dj_skills.py",
    ),
    "tools/maintenance/beat_ticks.py": ("tools/tests/unit/test_audio_cache_identity.py",),
    "tools/maintenance/check_review_manifest.py": ("tools/tests/unit/test_review_manifest.py",),
    "utils/commands/music_handler.py": (
        "tools/tests/unit/test_records_startup_cleanup.py",
        "tools/tests/unit/test_music_handler_records_requests.py",
        "tools/tests/unit/test_dj_skills.py",
    ),
    "utils/social/agent_board_verify.py": ("tools/tests/unit/test_agent_boards.py",),
    "utils/social/kaia_twitch.py": ("tools/tests/unit/test_twitch.py",),
    "utils/social/social_tasks.py": ("tools/tests/unit/test_twitch.py",),
    "utils/social/kaia_social_responder.py": ("tools/tests/unit/test_social_reply_retries.py",),
    "utils/social/social_bluesky_polling.py": ("tools/tests/unit/test_social_reply_retries.py",),
    "tools/maintenance/twitch_login.py": ("tools/tests/unit/test_twitch.py",),
    "utils/core/kaia_dream.py": ("tools/tests/unit/test_memory_anchors.py", "tools/tests/unit/test_beliefs_store.py",
                                 "tools/tests/unit/test_memory_layer_regressions.py",
                                 "tools/tests/unit/test_kaia_reading.py"),
    "utils/core/kaia_monologue.py": ("tools/tests/unit/test_monologue_observation.py",
                                     "tools/tests/unit/test_kaia_day.py"),
    "utils/core/kaia_mood.py": ("tools/tests/unit/test_kaia_reading.py",),
    "utils/core/grounding_notes.py": ("tools/tests/unit/test_kaia_day.py", "tools/tests/unit/test_kaia_home.py",
                                     "tools/tests/unit/test_answered_line.py"),
    "knowledge_base/kaia_home.md": ("tools/tests/unit/test_kaia_home.py",),
    "utils/radio/log.py": ("tools/tests/unit/test_kaia_day.py",),
    "utils/core/conversation_beliefs.py": ("tools/tests/unit/test_conversation_beliefs.py",),
    "utils/core/relationship_manager.py": (
        "tools/tests/unit/test_memory_anchors.py",
        "tools/tests/unit/test_relationship_events.py",
    ),
    "utils/core/safety_pipeline.py": ("tools/tests/unit/test_response_filters.py",),
    "utils/admin/sources.py": ("tools/tests/unit/test_admin_dashboard.py",),
    "utils/audio/process_lifecycle.py": (
        "tools/tests/unit/test_records.py",
        "tools/tests/unit/test_strudel_source_restart.py",
        "tools/tests/unit/test_radio_close_stream.py",
    ),
    "utils/audio/strudel_engine.py": (
        "tools/tests/unit/test_strudel_source_restart.py",
        "tools/tests/unit/test_strudel_engine_environment.py",
        "tools/tests/unit/test_strudel_session_lifecycle.py",
    ),
    "utils/audio/strudel_session.py": ("tools/tests/unit/test_strudel_session_lifecycle.py",),
    "utils/commands/art_handler.py": (
        "tools/tests/unit/test_kaia_sheep.py",
        "tools/tests/unit/test_art_intent.py",
    ),
    "utils/radio/kiwi.py": (
        "tools/tests/unit/test_radio_close_stream.py",
        "tools/tests/unit/test_radio_listening.py",
        "tools/tests/unit/test_radio_live_cleanup.py",
        "tools/tests/unit/test_kiwi_public_hosts.py",
    ),
    "utils/radio/live.py": (
        "tools/tests/unit/test_radio_listening.py",
        "tools/tests/unit/test_radio_live_cleanup.py",
        "tools/tests/unit/test_kiwi_public_hosts.py",
    ),
    "utils/radio/scanner.py": ("tools/tests/unit/test_local_scanner.py", "tools/tests/unit/test_ledger_repair.py",
                               "tools/tests/unit/test_scanner_streets.py"),
    "utils/radio/streets.py": ("tools/tests/unit/test_scanner_streets.py",),
    "tools/maintenance/fetch_street_names.py": ("tools/tests/unit/test_scanner_streets.py",),
    "utils/radio/waterfall.py": ("tools/tests/unit/test_local_scanner.py",),
    "utils/radio/ledger.py": (
        "tools/tests/unit/test_local_scanner.py",
        "tools/tests/unit/test_ledger_repair.py",
        "tools/tests/unit/test_radio_ledger_concurrency.py",
    ),
}


def changed_paths() -> list[str]:
    base = os.environ.get("CI_DIFF_BASE", "").strip()
    head = os.environ.get("CI_DIFF_HEAD", "HEAD").strip() or "HEAD"
    if not base or set(base) == {"0"}:
        # New branch/manual run: inspect the current commit only.
        result = subprocess.run(
            ["git", "diff-tree", "--no-commit-id", "--name-only", "-r", head],
            cwd=ROOT, check=True, capture_output=True, text=True,
        )
    else:
        result = subprocess.run(
            ["git", "diff", "--name-only", "--diff-filter=ACMRT", base, head],
            cwd=ROOT, check=True, capture_output=True, text=True,
        )
    return sorted({line.strip() for line in result.stdout.splitlines() if line.strip()})


def select_tests(paths: list[str]) -> list[Path]:
    selected = {p for p in BASELINE if p.is_file()}
    available = {
        p.relative_to(ROOT).as_posix(): p
        for sub in ("unit", "integration")
        for p in (TESTS / sub).rglob("test_*.py")
    }

    high_fan_in_guard = "tools/tests/unit/test_ci_high_fan_in_coverage.py"
    if high_fan_in_guard in available and any(rel.endswith(".py") for rel in paths):
        selected.add(available[high_fan_in_guard])

    for rel in paths:
        if rel in available:
            selected.add(available[rel])
            continue

        # Explicit behavior mappings also cover non-Python assets such as the
        # DJ booth page. Apply them before the Python-only import discovery.
        for test_rel in RELATED_TESTS.get(rel, ()):
            if test_rel in available:
                selected.add(available[test_rel])

        if not rel.endswith(".py") or rel.startswith("tools/tests/"):
            continue

        # A handler is reached through the registry, which is what the
        # acceptance matrix imports: a change to any of them runs it.
        if rel.startswith("utils/commands/"):
            matrix = "tools/tests/unit/test_every_command_answers.py"
            if matrix in available:
                selected.add(available[matrix])

        # TTRPG has its own path-triggered workflow, but run the focused suite
        # here too when the underlying game logic itself changes.
        if rel.startswith("utils/ttrpg/"):
            selected.update(p for name, p in available.items()
                            if name.startswith("tools/tests/unit/ttrpg/"))
            continue

        stem = Path(rel).stem
        direct = [p for name, p in available.items() if Path(name).name == f"test_{stem}.py"]
        selected.update(direct)
        selected.update(importing_tests(rel, available))

    return sorted(selected)


#: Limit import-derived fan-out for ubiquitous modules. Any production module that
#: exceeds this limit must be covered by an explicit RELATED_TESTS entry and the
#: independent REQUIRED_RELATED_TESTS guard in test_ci_test_selection.py.
MAX_IMPORTERS = 40


def find_importers(
    rel: str,
    available: dict,
    test_sources: dict[Path, str] | None = None,
) -> list[Path]:
    """Return every unit/integration test importing this module.

    The optional source cache lets the audit test scan all production modules
    without rereading every test file for every candidate. Normal selection
    keeps the original on-demand file reads.
    """
    if not rel.endswith(".py"):
        return []
    dotted = rel[:-3].replace("/", ".")
    package, _, stem = dotted.rpartition(".")
    patterns = [re.compile(rf"\b{re.escape(dotted)}\b")]
    if package:
        patterns.append(re.compile(
            rf"from\s+{re.escape(package)}\s+import\s+(?:\([^)]*|[^\n]*)\b{re.escape(stem)}\b"))
    hits = []
    for path in available.values():
        try:
            if test_sources is not None and path in test_sources:
                text = test_sources[path]
            else:
                text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        if any(pattern.search(text) for pattern in patterns):
            hits.append(path)
    return hits


def importing_tests(rel: str, available: dict) -> list[Path]:
    """Return import-derived tests unless the module exceeds the fan-out cap.

    High-fan-in modules are selected through explicit behavior mappings rather
    than silently expanding every change into a large fraction of the suite.
    """
    hits = find_importers(rel, available)
    return hits if len(hits) <= MAX_IMPORTERS else []


def main() -> int:
    paths = changed_paths()
    tests = select_tests(paths)

    print("Changed paths:")
    print("\n".join(f"  {p}" for p in paths) or "  (none detected)")
    print("Focused test files:")
    for test in tests:
        print(f"  {test.relative_to(ROOT).as_posix()}")

    # Syntax checks are cheap and do not import modules, connect to services,
    # or start model runners.
    for root_name in ("utils", "tools"):
        result = subprocess.run(
            [sys.executable, "-m", "compileall", "-q", root_name],
            cwd=ROOT,
        )
        if result.returncode:
            return result.returncode

    # These checks are deterministic unit tests only. Never include tests
    # needing an external service, network, GPU, or a long-running sweep.
    pytest_args = [
        sys.executable, "-m", "pytest", "-q",
        "-m", "not ollama and not gpu and not slow and not network",
        *[str(p.relative_to(ROOT)) for p in tests],
    ]
    if os.environ.get("CI_COVERAGE") == "1":
        pytest_args.extend([
            "--cov=utils",
            "--cov-report=term-missing:skip-covered",
            "--cov-report=xml:coverage.xml",
            "--cov-report=json:coverage.json",
        ])
    return subprocess.run(pytest_args, cwd=ROOT, check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main())
