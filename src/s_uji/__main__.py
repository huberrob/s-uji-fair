"""python -m s_uji [folder]; also works when this file is started directly (IDE "run file")."""
if __package__ in (None, ""):                      # started as a script: no parent package, add src/ to the path
    import os
    import sys
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from s_uji.cli import main
else:
    from .cli import main

if __name__ == "__main__":
    main()
