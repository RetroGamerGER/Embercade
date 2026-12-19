import os
import sys

# Gettext's explicit frontend language belongs to the frontend process.
# An empty marker represents an unset host LANGUAGE, "=" an explicitly empty one.
parent_language = os.environ.pop("EMBERCADE_FRONTEND_PARENT_LANGUAGE", None)
if parent_language == "":
    os.environ.pop("LANGUAGE", None)
elif parent_language is not None and parent_language.startswith("="):
    os.environ["LANGUAGE"] = parent_language[1:]

# Status polling does not need to import the emulator and installer stack.
if sys.argv[1:2] == ["updates"]:
    from embercade.update_client import request
    raise SystemExit(request(sys.argv[2:]))

from embercade.cli import main

raise SystemExit(main())

