import os
import tempfile

# Set before the app is imported, so tests never touch the real library or real keys.
os.environ["LOOMTONE_DATA"] = tempfile.mkdtemp(prefix="loomtone-test-")
os.environ["OPENAI_API_KEY"] = ""
os.environ["MODELSLAB_API_KEY"] = ""
