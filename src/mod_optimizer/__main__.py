"""Package entry point used by both python -m and the frozen Windows app."""

# Keep this as an absolute import: PyInstaller executes this file as the
# frozen application's __main__ module, where a relative import has no
# package parent and raises "attempted relative import with no known parent".
from mod_optimizer.cli import main

if __name__ == "__main__":
    main()
