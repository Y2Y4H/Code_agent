class ManualClock:
    def __init__(self, now: float = 0.0):
        self.now = now
    def advance(self, seconds: float) -> None:
        self.now += seconds
