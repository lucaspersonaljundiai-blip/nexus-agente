"""Explicit Render entry point; disabled unless the private V7 flag is set."""
import os
from .v7_questionnaire_wsgi import build_application

application = build_application(os.environ)
