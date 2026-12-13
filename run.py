"""Entry point for running from source (python run.py) and for the PyInstaller build."""
import multiprocessing

if __name__ == "__main__":
    multiprocessing.freeze_support()
    from mr_studio.app import main

    main()
