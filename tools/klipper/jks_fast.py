"""Makes Klipper start quickly with JKS on a slow printer, like a Creality pad.

Klipper translates every macro again at every start. On a slow pad that takes minutes, and nothing gets an answer in that
time. This keeps the translated macros in a file, so only a macro that changed is translated again. It changes nothing
about what a macro does. tools/jks_root.py copies it next to Klipper's own extras.

It also keeps an older Klipper from stopping when a program hangs up at the moment Klipper wants to answer it.

    python3 jks_fast.py KLIPPY_FOLDER CONFIG CACHE     translate all macros of a config beforehand
"""
import hashlib
import importlib.util
import logging
import marshal
import os
import sys
import types


def version():
    import jinja2
    return ('jks_fast 1', sys.version, importlib.util.MAGIC_NUMBER, getattr(jinja2, '__version__', '?'))


class Cache:
    def __init__(self, path):
        self.path, self.known, self.used, self.new = path, {}, {}, 0
        try:
            with open(path, 'rb') as f:
                ver, known = marshal.loads(f.read())
            if ver == version() and isinstance(known, dict):
                self.known = known
        except Exception:               # no file yet, or half a file: everything is translated again
            pass

    def hook(self, env):
        was = env.compile

        def compile(source, *a, **k):
            if a or k or not isinstance(source, str):
                return was(source, *a, **k)
            key = hashlib.sha256(source.encode('utf-8', 'surrogatepass')).digest()
            code = self.known.get(key)
            if not isinstance(code, types.CodeType):
                code = was(source)
                self.new += 1
            self.used[key] = code
            return code
        env.compile = compile

    def save(self):
        if not self.new and len(self.used) == len(self.known):
            return
        tmp = '%s.%d' % (self.path, os.getpid())
        try:
            with open(tmp, 'wb') as f:
                f.write(marshal.dumps((version(), self.used)))
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.path)
            self.known, self.new = dict(self.used), 0
        except Exception as e:          # a full disk must not stop a printer
            logging.warning('jks_fast: could not save %s: %s', self.path, e)
            try:
                os.remove(tmp)
            except OSError:
                pass


class Gone:
    """Stands in for a program that hung up."""
    def read_callback(self, eventtime):
        pass
    write_callback = read_callback


class Fds(dict):
    def __missing__(self, key):
        return Gone()

    def copy(self):
        return Fds(self)


class Fast:
    def __init__(self, config):
        printer = config.get_printer()
        self.cache = Cache(os.path.expanduser(config.get('cache')))
        self.cache.hook(printer.load_object(config, 'gcode_macro').env)
        reactor = printer.get_reactor()
        if type(getattr(reactor, '_fds', None)) is dict:
            reactor._fds = Fds(reactor._fds)
        printer.register_event_handler('klippy:ready', self.ready)

    def ready(self):
        logging.info('jks_fast: %d macros, %d translated now', len(self.cache.used), self.cache.new)
        self.cache.save()


def load_config(config):
    return Fast(config)


class Nothing:
    """A printer that is only good for reading a config."""
    def __init__(self, path):
        self.path = path

    def get_start_args(self):
        return {'config_file': self.path}

    def lookup_object(self, *a):
        return self

    def __getattr__(self, name):
        return lambda *a, **k: None


def build(klippy, path, cache):
    sys.path.insert(0, klippy)
    import configfile
    from extras import gcode_macro
    printer = Nothing(path)
    c = Cache(cache)
    env = gcode_macro.PrinterGCodeMacro(types.SimpleNamespace(get_printer=lambda: printer)).env
    c.hook(env)
    config = configfile.PrinterConfig(printer).read_config(path)
    for section in config.get_prefix_sections(''):
        if section.get_name().split()[0] in ('gcode_macro', 'delayed_gcode'):
            try:
                env.compile(section.get('gcode'))
            except Exception as e:      # Klipper itself says what is wrong with it
                print('skipped %s: %s' % (section.get_name(), e))
    c.save()
    return len(c.used)


if __name__ == '__main__':
    print('%d macros are ready' % build(*sys.argv[1:4]))
