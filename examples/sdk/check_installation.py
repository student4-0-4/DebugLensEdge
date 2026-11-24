"""Confirm that the DebugLens Python SDK is installed and importable.

Run with any Python 3.11+ interpreter that has the SDK installed:

    python examples/sdk/check_installation.py
"""

import debuglens

print(f"DebugLens SDK {debuglens.__version__} is installed.")
