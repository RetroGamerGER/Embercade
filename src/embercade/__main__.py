import os

from embercade.cli import main

# Gettext's explicit frontend language belongs to the frontend process.
# An empty marker represents an unset host LANGUAGE, "=" an explicitly empty one.
parent_language = os.environ.pop("EMBERCADE_FRONTEND_PARENT_LANGUAGE", None)
if parent_language == "":
    os.environ.pop("LANGUAGE", None)
elif parent_language is not None and parent_language.startswith("="):
    os.environ["LANGUAGE"] = parent_language[1:]

raise SystemExit(main())

