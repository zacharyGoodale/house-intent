"""The unit tests run against the fictional demo home (demo/): its registry snapshot, stub state and config."""
import os

from house_intent.config import DEMO_CONFIG_DIR

# Forced, not defaulted: a developer's own $HOUSE_INTENT_CONFIG_DIR must not leak into the demo-home tests.
os.environ["HOUSE_INTENT_CONFIG_DIR"] = str(DEMO_CONFIG_DIR)
