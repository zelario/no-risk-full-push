"""Shared by the tests of the API."""

import json
import unittest
from types import SimpleNamespace

from fastapi.testclient import TestClient

from src.main import app

CONDITIONS = {"version": "f1_26", "track_id": "malaysia_sepang", "mode": "race", "weather": "dry"}


class FakeGemini:
    """Stands in for the Gemini client, so tests never use the network or spend tokens."""

    def __init__(self, reply=None, error=None):
        self.reply, self.error, self.request = reply, error, None
        self.models = self

    def generate_content(self, **request):
        self.request = request
        if self.error:
            raise self.error
        return SimpleNamespace(text=json.dumps(self.reply))


class ApiTestCase(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app, base_url="http://localhost")  # without "with", so the UDP port is not opened
