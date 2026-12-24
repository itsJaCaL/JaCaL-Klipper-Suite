import hashlib


class BaseTarget:
    def __init__(self, validator=None):
        self.multipart_filename = self.multipart_content_type = None
        self._started = self._finished = False

    def start(self):
        self._started = True
        self.on_start()

    def data_received(self, chunk):
        self.on_data_received(chunk)

    def finish(self):
        self.on_finish()
        self._finished = True

    def on_start(self):
        pass

    def on_data_received(self, chunk):
        pass

    def on_finish(self):
        pass


class ValueTarget(BaseTarget):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self._parts = []

    def on_data_received(self, chunk):
        self._parts.append(bytes(chunk))

    @property
    def value(self):
        return b''.join(self._parts)


class FileTarget(BaseTarget):
    def __init__(self, filename, allow_overwrite=True, *a, **k):
        super().__init__(*a, **k)
        self.filename = filename() if callable(filename) else filename
        self._mode = 'wb' if allow_overwrite else 'xb'
        self._fd = None

    def on_start(self):
        self._fd = open(self.filename, self._mode)

    def on_data_received(self, chunk):
        if self._fd:
            self._fd.write(chunk)

    def on_finish(self):
        if self._fd:
            self._fd.close()
            self._fd = None


class SHA256Target(BaseTarget):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self._hash = hashlib.sha256()

    def on_data_received(self, chunk):
        self._hash.update(chunk)

    @property
    def value(self):
        return self._hash.hexdigest()
