"""Stands in for streaming-form-data, which needs a C compiler. Reads an upload piece by piece, so a big G-code file
never has to fit in memory. Same names and the same way of using it as the real one, for what Moonraker uses."""
import re


class ParseFailedException(Exception):
    pass


class StreamingFormDataParser:
    MAX_HEAD = 16384

    def __init__(self, headers, strict=False):
        kind = next((v for k, v in dict(headers).items() if k.lower() == 'content-type'), '')
        if isinstance(kind, bytes):
            kind = kind.decode('latin-1')
        m = re.search(r';\s*boundary=(?:"([^"]+)"|([^;\s]+))', kind, re.I)
        if not kind.lower().strip().startswith('multipart/form-data') or not m:
            raise ParseFailedException('not an upload form')
        self._edge = b'\r\n--' + (m.group(1) or m.group(2)).encode('latin-1')
        self._buf = b'\r\n'             # so the first edge looks like the others
        self._state = 'before'
        self._targets, self._now = {}, []

    def register(self, name, target):
        self._targets.setdefault(name, []).append(target)

    def data_received(self, data):
        if not data or self._state == 'end':
            return
        self._buf += data
        while self._step():
            pass

    def _step(self):
        """One piece of work. False when it needs more data first."""
        if self._state in ('before', 'body'):
            at = self._buf.find(self._edge)
            keep = len(self._buf) - len(self._edge) + 1     # what could still be the start of an edge
            end = at if at >= 0 else max(keep, 0)
            if end and self._state == 'body':
                for t in self._now:
                    t.data_received(self._buf[:end])
            self._buf = self._buf[end:]
            if at < 0:
                return False
            if self._state == 'body':
                for t in self._now:
                    t.finish()
            self._buf, self._state, self._now = self._buf[len(self._edge):], 'edge', []
        elif self._state == 'edge':
            if len(self._buf) < 2:
                return False
            if self._buf[:2] == b'--':
                self._state = 'end'
                return False
            if self._buf[:2] != b'\r\n':
                raise ParseFailedException('the upload is damaged')
            self._state = 'head'
        else:
            # the head starts with the line end after the edge, so a part without a head works too
            at = self._buf.find(b'\r\n\r\n')
            if at < 0:
                if len(self._buf) > self.MAX_HEAD:
                    raise ParseFailedException('the upload is damaged')
                return False
            head, self._buf, self._state = self._buf[:at].decode('utf-8', 'replace'), self._buf[at + 4:], 'body'
            self._start(head)
        return True

    def _start(self, head):
        line = re.search(r'^content-disposition:\s*form-data\s*(;.*)$', head, re.I | re.M)
        if not line:
            raise ParseFailedException('a part of the upload has no name')
        got = {k.lower(): q.replace('\\"', '"').replace('%22', '"') if q or not w else w
               for k, q, w in re.findall(r';\s*([\w*]+)=(?:"((?:[^"\\]|\\.)*)"|([^;\s]*))', line.group(1))}
        kind = re.search(r'^content-type:\s*(.+?)\s*$', head, re.I | re.M)
        self._now = self._targets.get(got.get('name'), [])
        for t in self._now:
            t.multipart_filename = got.get('filename')
            t.multipart_content_type = kind.group(1) if kind else None
            t.start()
