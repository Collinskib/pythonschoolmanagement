#!/bin/bash
# Get the absolute path of wherever this script is sitting right now
SCRIPT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"

# Force Python to execute using the explicit relative binary on the drive
"$SCRIPT_DIR/venv/bin/python3" "$SCRIPT_DIR/manage.py" runserver
