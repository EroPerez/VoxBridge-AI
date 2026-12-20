"""Frozen executable entry; dispatch only known application modules."""
import multiprocessing
import runpy
import sys

if __name__ == "__main__":
    multiprocessing.freeze_support()
    from voxbridge.runtime import MODULES, initialize_data
    initialize_data()
    aliases = {"--install-models": ("scripts.install_models", "--download"),
               "--verify-models": ("scripts.install_models", "--verify"),
               "--model-smoke": ("scripts.model_smoke",)}
    if len(sys.argv) > 1 and sys.argv[1] in aliases:
        module, *flags = aliases[sys.argv[1]]
        sys.argv = [module, *flags, *sys.argv[2:]]
        runpy.run_module(module, run_name="__main__", alter_sys=True)
    elif len(sys.argv) > 1 and sys.argv[1] == "--vb-run":
        if len(sys.argv) < 3 or sys.argv[2] not in MODULES:
            raise SystemExit("Unsupported VoxBridge child command")
        module = sys.argv[2]
        sys.argv = [module, *sys.argv[3:]]
        runpy.run_module(module, run_name="__main__", alter_sys=True)
    else:
        from voxbridge.desktop_window import detach_console
        if detach_console(sys.argv[1:]):
            sys.exit(0)
        from voxbridge.studio import main
        main()
