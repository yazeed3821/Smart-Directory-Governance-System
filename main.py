import argparse
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(ROOT, "src"))

DEFAULT_DATA_ROOT = os.path.join(os.path.expanduser("~"), "SDGS_Data")


def build_app(data_root=DEFAULT_DATA_ROOT):
    import database
    import scanner as sc
    from governance_engine import GovernanceEngine

    os.makedirs(data_root, exist_ok=True)
    db = database.initialize_database(os.path.join(data_root, "sdgs_database.db"))
    engine = GovernanceEngine(db, sc.scanner, data_root=data_root)
    for folder in (data_root, engine.quarantine_dir, engine.archive_dir):
        norm = sc._norm(folder)
        if norm not in sc.SYSTEM_EXCLUSIONS:
            sc.SYSTEM_EXCLUSIONS.append(norm)
    return db, engine


def main(argv=None):
    parser = argparse.ArgumentParser(description="Smart Directory Governance System")
    parser.add_argument("--scan", action="store_true", help="run one scan and exit")
    parser.add_argument("--data-root", default=DEFAULT_DATA_ROOT,
                        help="folder for the database, Quarantine and Archive")
    args = parser.parse_args(argv)

    db, engine = build_app(args.data_root)

    if args.scan:
        summary = engine.run_scan("manual")
        for key, value in summary.items():
            print(f"{key:12s}: {value}")
        return 0

    try:
        import ui
    except ImportError:
        print("The UI package (src/ui) is not available yet. Use:  python main.py --scan")
        return 1
    engine.start_scheduler()
    try:
        ui.run(db, engine)
    finally:
        engine.stop_scheduler()
    return 0

if __name__ == "__main__":
    sys.exit(main())
