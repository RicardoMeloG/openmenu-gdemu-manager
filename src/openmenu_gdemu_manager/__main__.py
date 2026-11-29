import logging
import sys


def main():
    # The flow test must redirect runtime data before config.paths computes it.
    from .app.flow_test_env import FlowTestPathError, prepare_environment
    try:
        flow_test = prepare_environment(sys.argv)
    except FlowTestPathError as exc:
        print(exc, file=sys.stderr)
        raise SystemExit(2) from exc
    from .config.paths import migrate_legacy_runtime_data
    from .app.logger import setup_logging, install_qt_logging, operation_context

    setup_logging()
    with operation_context("startup"):
        try:
            if flow_test is None:
                migrate_legacy_runtime_data()
            # Qt/UI imports must follow logging so portable DLL failures survive.
            from .app.bootstrap import run
            install_qt_logging()
        except Exception:
            logging.getLogger(__name__).exception("Application startup failed")
            raise
    run()


if __name__ == "__main__":
    main()
