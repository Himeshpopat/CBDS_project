"""Bounded, expiring process-local state for the existing single-worker service."""
from dataclasses import dataclass, field
import secrets
import threading
import time


@dataclass
class Conversation:
    owner: tuple
    touched: float = field(default_factory=time.monotonic)
    history: list = field(default_factory=list)
    lock: object = field(default_factory=threading.Lock)
    cancelled: bool = False


class State:
    def __init__(self):
        self.lock = threading.Lock()
        self.entries = {}
        self.slots = threading.BoundedSemaphore(2)
        self.day = ""
        self.requests = 0
        self.tokens_today = 0
        self.neurons_today = 0.0
        self.minute_window = []
        self.cooldown_until = 0.0
        self.metrics = {"requests": 0, "failures": 0, "tokens": 0, "neurons": 0.0, "fallbacks": 0}

    def purge(self):
        with self.lock:
            now = time.monotonic()
            for key, value in list(self.entries.items()):
                if now - value.touched > 1800:
                    value.cancelled = True
                    value.history.clear()
                    del self.entries[key]

    def get(self, token, owner):
        self.purge()
        with self.lock:
            if token:
                item = self.entries.get(token)
                if not item or item.owner != owner:
                    return None, None
                return token, item
            if len(self.entries) >= 128:
                return None, None
            token = secrets.token_urlsafe(24)
            item = Conversation(owner=owner)
            self.entries[token] = item
            return token, item

    def clear(self, owner):
        with self.lock:
            for key, value in list(self.entries.items()):
                if value.owner == owner:
                    value.cancelled = True
                    value.history.clear()
                    del self.entries[key]

    def reserve(self, cap, rpm_cap=10, token_cap=250000, neuron_cap=None, tokens=0, neurons=0.0, check_only=False):
        with self.lock:
            now_mono = time.monotonic()
            day = time.strftime("%Y-%m-%d", time.gmtime())
            if self.day != day:
                self.day, self.requests, self.tokens_today, self.neurons_today = day, 0, 0, 0.0
            if now_mono < self.cooldown_until:
                return False
            if self.requests >= cap or self.tokens_today + tokens >= token_cap:
                return False
            if neuron_cap is not None and self.neurons_today + neurons >= neuron_cap:
                return False
            cutoff = now_mono - 60.0
            self.minute_window = [t for t in self.minute_window if t > cutoff]
            if len(self.minute_window) >= rpm_cap:
                return False
            if check_only:
                return True
            self.minute_window.append(now_mono)
            self.requests += 1
            self.tokens_today += tokens
            self.neurons_today += neurons
            self.metrics["requests"] += 1
            return True

    def record(self, tokens=0, neurons=0.0, failed=False, fallback=False, reserved=False):
        with self.lock:
            if not reserved:
                self.tokens_today += tokens
                self.neurons_today += float(neurons or 0.0)
            self.metrics["tokens"] += tokens
            self.metrics["neurons"] += float(neurons or 0.0)
            self.metrics["failures"] += int(failed)
            self.metrics["fallbacks"] += int(fallback)

    def cooldown(self):
        with self.lock:
            self.cooldown_until = time.monotonic() + 60

    def start_cleanup(self):
        def cleanup():
            while True:
                time.sleep(60)
                self.purge()
        threading.Thread(target=cleanup, name="cbds-agent-expiry", daemon=True).start()
