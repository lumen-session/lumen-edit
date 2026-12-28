"""What lumen-edit's window tells: matches found and replaced, a big file on its way, a pressed button. On Xvfb, with
the program as it is installed: window_test.py PREFIX/bin/lumen-edit."""
import importlib.machinery, importlib.util, os, sys, tempfile, time, unittest

loader = importlib.machinery.SourceFileLoader("lumen_edit", sys.argv.pop(1))
edit = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
sys.dont_write_bytecode = True
loader.exec_module(edit)
from gi.repository import GLib, Gtk

app = edit.Edit()
app.register(None)
_ = edit._


def until(true, ms=8000):
    end = time.monotonic() + ms / 1000
    while not true() and time.monotonic() < end:
        if not GLib.MainContext.default().iteration(False):
            time.sleep(.002)
    return true()


def walk(w):
    yield w
    if isinstance(w, Gtk.Container):
        for c in w.get_children():
            yield from walk(c)


def look(button, state):
    """The bytes of a button drawn in a state."""
    import cairo
    button.set_state_flags(state, False)
    until(lambda: False, 400)       # the theme's transitions
    size = button.get_allocation()
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, size.width, size.height)
    button.draw(cairo.Context(s))
    s.flush()
    button.unset_state_flags(state)
    return bytes(s.get_data())


class WindowTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.errors = []
        self.old, edit.Window._error = edit.Window._error, lambda w, text: self.errors.append(text)

    def tearDown(self):
        for w in app.get_windows():
            w.destroy()
        edit.Window._error = self.old
        self.dir.cleanup()

    def file(self, name, text):
        path = os.path.join(self.dir.name, name)
        with open(path, "w") as f:
            f.write(text)
        return path

    def open(self, text):
        w = app.window(self.file("a.txt", text))
        w.bar.set_search_mode(True)
        return w

    def button(self, w, label):
        return next(b for b in walk(w) if type(b) is Gtk.Button and b.get_label() == label)

    def selected(self, w):
        bounds = w.buffer.get_selection_bounds()
        return (bounds[0].get_offset(), bounds[1].get_offset()) if bounds else None

    def text(self, w):
        return w.buffer.get_text(*w.buffer.get_bounds(), True)

    def test_find_next_previous(self):
        w = self.open("one two one two one\n")
        w.find_entry.set_text("one")
        self.assertTrue(until(lambda: self.selected(w) == (0, 3)))
        self.button(w, _("Next")).clicked()
        self.assertEqual(self.selected(w), (8, 11))
        self.button(w, _("Next")).clicked()
        self.button(w, _("Next")).clicked()         # around the end
        self.assertEqual(self.selected(w), (0, 3))
        self.button(w, _("Previous")).clicked()
        self.assertEqual(self.selected(w), (16, 19))

    def test_not_found(self):
        w = self.open("one two\n")
        w.find_entry.set_text("three")
        self.assertTrue(until(lambda: w.status.get_text() == _("Not found")))
        w.find_entry.set_text("two")
        self.assertTrue(until(lambda: self.selected(w) == (4, 7)))
        self.assertIn(_("Line"), w.status.get_text())
        w.settings.set_search_text("three")
        self.button(w, _("All")).clicked()
        self.assertEqual(w.status.get_text(), _("Not found"))
        w.bar.set_search_mode(False)
        self.assertIn(_("Line"), w.status.get_text())

    def test_replace(self):
        w = self.open("one two one two one\n")
        w.find_entry.set_text("one")
        until(lambda: self.selected(w))
        w.replace_entry.set_text("one1")
        self.button(w, _("Replace")).clicked()
        self.assertEqual(self.text(w), "one1 two one two one\n")
        self.assertEqual(self.selected(w), (9, 12))
        w.buffer.select_range(w.buffer.get_iter_at_offset(5), w.buffer.get_iter_at_offset(8))
        self.button(w, _("Replace")).clicked()      # what is selected is not a match: it is left
        self.assertEqual(self.text(w), "one1 two one two one\n")
        self.button(w, _("All")).clicked()
        self.assertEqual(self.text(w), "one11 two one1 two one1\n")
        self.assertEqual(w.status.get_text(), _("Replaced: %d") % 3)
        self.assertEqual(self.errors, [])

    def test_replace_all_in_a_big_one(self):
        w = self.open("one two\n" * 1000)
        limit, edit.BIG = edit.BIG, 1000
        try:
            w.settings.set_search_text("one")
            b = self.button(w, _("All"))
            b.clicked()
            self.assertIsInstance(b.get_child(), Gtk.Spinner)
            self.assertFalse(b.get_sensitive())
            self.assertTrue(until(b.get_sensitive))
            self.assertEqual(w.status.get_text(), _("Replaced: %d") % 1000)
            self.assertEqual(b.get_label(), _("All"))
            w.settings.set_search_text("two")
            b.clicked()
            w.destroy()                             # closed before it begins
            until(lambda: False, 200)
        finally:
            edit.BIG = limit

    def test_big_file(self):
        path = self.file("big.txt", "word word\n" * 100_000)
        w = app.window(path, 50)
        self.assertEqual((w.status.get_text(), w.path, w.view.get_editable()), (_("Opening…"), None, False))
        self.assertEqual(w.get_title(), "big.txt")
        self.assertTrue(w.spinner.get_visible())
        self.assertFalse(w.lookup_action("save").get_enabled())     # or it would be emptied
        self.assertIs(app.show_file(path), w)                       # not opened twice
        self.assertTrue(until(lambda: w.path == path))
        self.assertEqual(w.buffer.get_char_count(), 1_000_000)
        self.assertEqual(w.buffer.get_iter_at_mark(w.buffer.get_insert()).get_line(), 49)
        self.assertTrue(w.view.get_editable() and w.lookup_action("save").get_enabled())
        self.assertFalse(w.spinner.get_visible() or w.buffer.get_modified())
        self.assertIn(_("Line"), w.status.get_text())

    def test_a_text_being_measured_does_not_hold_the_rest(self):
        measuring = GLib.idle_add(lambda: True, priority=125)      # as GTK does, for seconds, with a big text
        try:
            path = self.file("big.txt", "one two\n" * 100_000)
            w = app.window(path)
            self.assertTrue(until(lambda: w.path == path))
            w.settings.set_search_text("one")
            self.button(w, _("All")).clicked()
            self.assertTrue(until(w.buffer.get_modified))
        finally:
            GLib.source_remove(measuring)

    def test_big_file_refused_or_closed(self):
        path = self.file("nul.txt", "x" * 600_000 + "\0")
        w = app.window(path)
        self.assertTrue(until(lambda: self.errors))
        self.assertIn(_("It is not a text file."), self.errors[0])
        self.assertEqual((w.path, w.loading, w.view.get_editable()), (None, None, True))
        w = app.window(self.file("big.txt", "word\n" * 200_000))
        w.destroy()
        until(lambda: False, 500)
        self.assertEqual(len(self.errors), 1)

    def test_pressed(self):
        w = self.open("one\n")
        until(lambda: False, 400)
        bar, head = self.button(w, _("Next")), w.header.get_children()[0]
        for b in (bar, head):
            hover = look(b, Gtk.StateFlags.PRELIGHT)
            self.assertNotEqual(look(b, Gtk.StateFlags.NORMAL), hover)
            self.assertNotEqual(look(b, Gtk.StateFlags.PRELIGHT | Gtk.StateFlags.ACTIVE), hover)


unittest.main()
