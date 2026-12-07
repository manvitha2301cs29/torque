import os
import tempfile

# tests use a throwaway database and known settings, never the real one
os.environ["TORQUE_DB"] = os.path.join(tempfile.mkdtemp(), "test.db")
os.environ["TORQUE_DEMO_PASSWORD"] = "torque123"
os.environ["TORQUE_STAFF_PASSWORD"] = "staff-test-pass"
os.environ["ANTHROPIC_API_KEY"] = ""
os.environ["TORQUE_REPEATABLE"] = "1"  # stops results depending on how busy the computer is
os.environ["TORQUE_WHATSAPP_LIVE"] = ""  # tests never send real WhatsApp messages
