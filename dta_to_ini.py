#!/usr/bin/python3
"""Drag-and-drop converter from Rock Band songs.dta to song.ini (YARG / Clone Hero).

GUI:  ./dta_to_ini.py [files...]
CLI:  ./dta_to_ini.py --cli [-o DIR] files...

Tags follow https://wiki.yarg.in/wiki/Song.ini. Difficulty tiers and the way
songs.dta values are read follow YARG.Core (SongEntry.RBCON.cs, DTAEntry.cs).
"""
import argparse
import re
import sys
from pathlib import Path


class ConvertError(Exception):
    pass


# ---------------------------------------------------------------- reading .dta

TOKEN = re.compile(r''';[^\n]*|"[^"]*"|'[^']*'|[()]|[^\s()"';]+''')


class Text(str):
    """A quoted string, so that "(" in a title is never taken for a bracket."""


def fix_encoding(s):
    """The file is read as Latin-1; recover UTF-8 or Windows-1252 text.

    The declared (encoding ...) is often wrong, but accented Latin-1 text is
    practically never valid UTF-8, so trying UTF-8 first is more reliable.
    """
    raw = s.encode("latin-1")
    for encoding in ("utf-8", "cp1252"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            pass
    return s


def parse_dta(data):
    """Return [(song node, its comment lines)] for every song in the file."""
    source = data.removeprefix(b"\xef\xbb\xbf").decode("latin-1")
    songs, stack, comments = [], [], []
    for token in TOKEN.findall(source):
        if token[0] == ";":
            comments.append(fix_encoding(token[1:].strip()))
        elif token == "(":
            if not stack:
                comments = []
            stack.append([])
        elif token == ")":
            if not stack:
                raise ConvertError("damaged file: unexpected ')'")
            node = stack.pop()
            if stack:
                stack[-1].append(node)
            else:
                songs.append((node, comments))
        elif stack:
            if token[0] in "\"'":
                token = Text(fix_encoding(token[1:-1]).replace("\\q", '"'))
            else:
                token = fix_encoding(token)
            stack[-1].append(token)
    if stack:
        raise ConvertError("damaged file: a ')' is missing")
    songs = [(n, c) for n, c in songs
             if n and isinstance(n[0], str) and any(isinstance(x, list) for x in n)]
    if not songs:
        raise ConvertError("no songs found in this file")
    return songs


def fields(node):
    """Turn (key value...) children into {key: [values]}."""
    return {c[0]: c[1:] for c in node if isinstance(c, list) and c and isinstance(c[0], str)}


def text(node, key):
    """First value of key as one clean line, or ''."""
    values = node.get(key) or [""]
    return " ".join(values[0].split()) if isinstance(values[0], str) else ""


def numbers(node, key):
    """All values of key as ints; accepts (key 1 2) and (key (1 2))."""
    values = node.get(key) or []
    if values and isinstance(values[0], list):
        values = values[0]
    try:
        return [int(float(v)) for v in values]
    except (TypeError, ValueError, OverflowError):
        return []


def number(node, key):
    values = numbers(node, key)
    return values[0] if values else None


# ------------------------------------------------------------------ converting

# Lowest rank for tiers 1-6; anything below the first is tier 0.
BAND = (163, 215, 243, 267, 292, 345)
GUITAR = (139, 176, 221, 267, 333, 409)
BASS = (135, 181, 228, 293, 364, 436)
DRUMS = (124, 151, 178, 242, 345, 448)
KEYS = (153, 211, 269, 327, 385, 443)
VOCALS = (132, 175, 218, 279, 353, 427)
REAL_GUITAR = (150, 205, 264, 323, 382, 442)
REAL_BASS = (150, 208, 267, 325, 384, 442)

GENRES = {
    "classicrock": "Classic Rock", "hiphoprap": "Hip-Hop/Rap", "indierock": "Indie Rock",
    "jrock": "J-Rock", "numetal": "Nu-Metal", "poprock": "Pop-Rock",
    "popdanceelectronic": "Pop/Dance/Electronic", "rbsoulfunk": "R&B/Soul/Funk",
    "reggaeska": "Reggae/Ska", "southernrock": "Southern Rock",
}
SUBGENRES = {
    "psychadelic": "Psychedelic",    # Harmonix's own misspelling
    "alternativerap": "Alternative Rap", "classicrock": "Classic Rock",
    "folkrock": "Folk Rock", "hardrock": "Hard Rock", "hiphop": "Hip-Hop",
    "indierock": "Indie Rock", "jrock": "J-Rock", "numetal": "Nu-Metal",
    "postrock": "Post-Rock", "progrock": "Prog Rock", "rockandroll": "Rock and Roll",
    "softrock": "Soft Rock", "southernrock": "Southern Rock", "synthpop": "Synthpop",
}


def pretty(name, known):
    """Turn a DTA symbol such as 'classicrock' into a display name."""
    if name.lower() in known:
        return known[name.lower()]
    return name.replace("_", " ").title() if name.islower() else name


def tier(rank, limits):
    """Rock Band rank to a 0-6 tier. A missing or zero rank means no such part."""
    if not rank or rank < 0:
        return -1
    return sum(rank >= limit for limit in limits)


def icon(song):
    """Which game or source the song came from."""
    origin = [v for v in song.get("game_origin", []) if isinstance(v, str)]
    if origin[:2] == ["#ifdef", "CUSTOMSOURCE"] and len(origin) > 2:
        return origin[2]
    if not origin:
        return ""
    ugc = number(song, "ugc") or "TRUE" in song.get("ugc", [])
    if origin[0] in ("#ifdef", "ugc", "ugc_plus") or origin[0] == "rb2" and ugc:
        return "customs"
    return origin[0]


def charter(song, comments):
    """The author field, or the comment older versions of Magma left instead."""
    if text(song, "author"):
        return text(song, "author")
    for line in comments:
        if line.startswith("Song authored by "):
            return line.removeprefix("Song authored by ").strip()
    return ""


def convert(node, comments):
    """Return song.ini tags as [(tag, value)] for one songs.dta entry."""
    song = fields(node)
    audio = fields(song.get("song", []))
    rank = {k.lower().replace("_", ""): number({k: v}, k)
            for k, v in fields(song.get("rank", [])).items()}

    def rank_tier(limits, *names):
        return next((t for n in names if (t := tier(rank.get(n), limits)) >= 0), -1)

    name = text(song, "name")
    if not name:
        raise ConvertError(f"song '{node[0]}' has no name")
    released, recorded = number(song, "year_released"), number(song, "year_recorded")
    if released is None and re.match(r"\d{4}", text(song, "date_released")):
        released = int(text(song, "date_released")[:4])
    preview = numbers(song, "preview")
    track = number(song, "album_track_number")
    scroll = number(song, "song_scroll_speed")
    parts = number(audio, "vocal_parts")
    vocals = rank_tier(VOCALS, "vocals")
    drums = rank_tier(DRUMS, "drum", "drums")
    if parts is None:
        parts = 1 if vocals >= 0 else 0
    master = [str(v).upper() for v in song.get("master", [])]
    gender = text(song, "vocal_gender").lower()
    author = charter(song, comments)
    tuning = {k: " ".join(map(str, numbers(song, k)))
              for k in ("real_guitar_tuning", "real_bass_tuning")}

    tags = [
        ("name", name),
        ("artist", text(song, "artist")),
        ("covered_by", text(song, "covered_by")),
        ("album", text(song, "album_name")),
        ("genre", pretty(text(song, "genre"), GENRES)),
        ("sub_genre", pretty(text(song, "sub_genre").replace("subgenre_", ""), SUBGENRES)),
        ("year", released or recorded),
        ("year_recorded", recorded),
        ("charter", author),
        ("charter_keys", text(song, "keys_author")),
        ("charter_pro_keys", text(song, "keys_author")),
        ("charter_pro_guitar", text(song, "strings_author")),
        ("charter_pro_bass", text(song, "strings_author")),
        ("album_track", track if track and track > 0 else None),
        ("playlist", text(song, "pack_name")),
        ("icon", icon(song)),
        ("tags", "cover" if master and master[0] in ("0", "FALSE") else ""),
        ("loading_phrase", text(song, "loading_phrase")),
        ("rating", number(song, "rating")),
        ("song_length", number(song, "song_length") or None),
        ("preview_start_time", preview[0] if len(preview) == 2 else None),
        ("preview_end_time", preview[1] if len(preview) == 2 else None),
        ("diff_band", rank_tier(BAND, "band")),
        ("diff_guitar", rank_tier(GUITAR, "guitar")),
        ("diff_bass", rank_tier(BASS, "bass")),
        ("diff_drums", drums),
        ("diff_drums_real", rank_tier(DRUMS, "realdrums", "drum", "drums")),
        ("diff_keys", rank_tier(KEYS, "keys")),
        ("diff_keys_real", rank_tier(KEYS, "realkeys")),
        ("diff_vocals", vocals),
        ("diff_vocals_harm",
         rank_tier(VOCALS, "harmvocals", "vocalharm", "vocals") if parts > 1 else -1),
    ]
    for tag, limits, key in (("guitar", REAL_GUITAR, "realguitar"), ("bass", REAL_BASS, "realbass")):
        value = rank_tier(limits, key)
        tags += [(f"diff_{tag}_real", value), (f"diff_{tag}_real_22", value)]
    tags += [
        # Rock Band drum charts are always 4-lane pro, with overdrive on note 116.
        ("pro_drums", "True" if drums >= 0 else None),
        ("multiplier_note", 116),
        ("hopo_frequency", number(audio, "hopo_threshold") or None),
        ("parts_vocals_harm", parts),
        ("vocal_gender", gender if gender in ("male", "female") else ""),
        # Rock Band stores a duration (2300 = normal); song.ini wants percent speed.
        ("vocal_scroll_speed",
         round(230000 / scroll) if scroll and scroll > 0 and scroll != 2300 else None),
        ("tuning_offset_cents", number(song, "tuning_offset_cents") or None),
        ("real_guitar_tuning", tuning["real_guitar_tuning"]),
        ("real_bass_tuning", tuning["real_bass_tuning"]),
    ]
    return [(tag, value) for tag, value in tags if value not in (None, "")]


def safe_name(name):
    """Make one path component safe: no separators, control chars, '.' or '..'."""
    name = re.sub(r'[\x00-\x1f\x7f/\\:*?"<>|]', "_", name).strip().rstrip(".")
    while len(name.encode()) > 200:
        name = name[:-1]
    return name or "_"


def save(folder, content):
    """Write song.ini without ever replacing a different one that is there."""
    folder.mkdir(parents=True, exist_ok=True)
    path, n = folder / "song.ini", 2
    while path.exists() or path.is_symlink():
        if path.is_file() and path.read_bytes() == content:
            return path
        path, n = folder / f"song ({n}).ini", n + 1
    path.write_bytes(content)
    return path


def convert_file(dta, out=None):
    """Convert one .dta. Returns (paths written, warnings).

    One song gives a song.ini right in the output folder (by default next to the
    .dta); a file with several songs gives one 'Artist - Name' folder per song.
    """
    dta = Path(dta)
    out = Path(out) if out else dta.parent
    songs, written, warnings = parse_dta(dta.read_bytes()), [], []
    for node, comments in songs:
        try:
            tags = convert(node, comments)
        except ConvertError as e:
            warnings.append(str(e))
            continue
        content = "[song]\r\n" + "".join(f"{k} = {v}\r\n" for k, v in tags)
        info = dict(tags)
        folder = out
        if len(songs) > 1:
            folder = out / safe_name(" - ".join(filter(None, (info.get("artist"), info["name"]))))
        path = save(folder, content.encode("utf-8"))
        written.append(path)
        if path.name != "song.ini":
            warnings.append(f"a different song.ini was already there, so this is '{path.name}'")
    if not written:
        raise ConvertError("; ".join(warnings))
    return written, warnings


def expand(paths):
    """Replace folders with the .dta files inside them; keep files as given."""
    out = []
    for p in map(Path, paths):
        if p.is_dir():
            out += sorted(q for q in p.rglob("*") if q.is_file() and q.suffix.lower() == ".dta")
        else:
            out.append(p)
    return out


# ------------------------------------------------------------------------- GUI

def run_gui(paths, out_root):
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, Gdk, Gio, GLib, Gtk

    class Window(Adw.ApplicationWindow):
        def __init__(self, app):
            super().__init__(application=app, title="DTA to song.ini",
                             default_width=560, default_height=560)
            self.out_root = out_root

            choose = Gtk.Button(label="Choose files…", halign=Gtk.Align.CENTER)
            choose.add_css_class("suggested-action")
            choose.add_css_class("pill")
            choose.connect("clicked", self.choose_files)
            heading = Gtk.Label(label="Drop songs.dta here")
            heading.add_css_class("title-1")
            hint = Gtk.Label(label="songs.dta files, or folders containing them")
            hint.add_css_class("dim-label")
            content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, vexpand=True,
                              valign=Gtk.Align.CENTER, margin_top=24, margin_bottom=24)
            for child in (Gtk.Image(icon_name="text-x-generic-symbolic", pixel_size=64),
                          heading, hint, choose):
                content.append(child)
            drop_area = Gtk.Box(vexpand=True, orientation=Gtk.Orientation.VERTICAL)
            drop_area.add_css_class("card")
            drop_area.append(content)

            self.folder_row = Adw.ActionRow(title="Save to", subtitle_lines=2, use_markup=False)
            self.folder_row.set_subtitle(str(out_root or "Same folder as the songs.dta"))
            change = Gtk.Button(label="Change…", valign=Gtk.Align.CENTER)
            change.connect("clicked", self.choose_folder)
            self.folder_row.add_suffix(change)
            options = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
            options.add_css_class("boxed-list")
            options.append(self.folder_row)

            self.results = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, visible=False)
            self.results.add_css_class("boxed-list")
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, margin_top=18,
                          margin_bottom=18, margin_start=18, margin_end=18)
            for child in (drop_area, options, self.results):
                box.append(child)
            view = Adw.ToolbarView(content=Gtk.ScrolledWindow(
                child=box, hscrollbar_policy=Gtk.PolicyType.NEVER))
            view.add_top_bar(Adw.HeaderBar())
            self.set_content(view)

            # The whole window accepts drops, not just the card.
            target = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
            target.connect("drop", self.on_drop)
            self.add_controller(target)

        def on_drop(self, _target, value, _x, _y):
            self.add([f.get_path() for f in value.get_files() if f.get_path()])
            return True

        def choose_files(self, _button):
            def done(dialog, result):
                try:
                    files = dialog.open_multiple_finish(result)
                except GLib.Error:
                    return    # cancelled
                self.add([f.get_path() for f in files if f.get_path()])
            Gtk.FileDialog(title="Choose songs.dta files").open_multiple(self, None, done)

        def choose_folder(self, _button):
            def done(dialog, result):
                try:
                    folder = dialog.select_folder_finish(result)
                except GLib.Error:
                    return    # cancelled
                if folder.get_path():
                    self.out_root = Path(folder.get_path())
                    self.folder_row.set_subtitle(str(self.out_root))
            Gtk.FileDialog(title="Save song.ini to").select_folder(self, None, done)

        def add(self, dropped):
            self.results.set_visible(True)
            found = expand(dropped)
            if not found:
                self.results.prepend(Adw.ActionRow(title="No .dta files found in that folder"))
            for path in found:
                self.convert_one(path)

        def convert_one(self, path):
            row = Adw.ActionRow(use_markup=False, title=path.name)
            try:
                written, warnings = convert_file(path, self.out_root)
                first = written[0]
                done = str(first) if len(written) == 1 else f"{len(written)} songs converted"
                row.set_subtitle("\n".join([done, *warnings]))
                name = "dialog-warning-symbolic" if warnings else "object-select-symbolic"
                folder = first.parent if len(written) == 1 else self.out_root or path.parent
                button = Gtk.Button(label="Open folder", valign=Gtk.Align.CENTER)
                button.connect("clicked", lambda _b: Gtk.FileLauncher(
                    file=Gio.File.new_for_path(str(folder))).launch(self, None, None))
                row.add_suffix(button)
            except Exception as e:
                row.set_subtitle(f"Couldn't convert: {e}")
                name = "dialog-error-symbolic"
            row.add_prefix(Gtk.Image(icon_name=name))
            self.results.prepend(row)

    def activate(app):
        window = Window(app)
        window.present()
        if paths:
            window.add(paths)

    app = Adw.Application(application_id="local.dtatoini",
                          flags=Gio.ApplicationFlags.NON_UNIQUE)
    app.connect("activate", activate)
    return app.run(None)


def main():
    ap = argparse.ArgumentParser(description="Convert Rock Band songs.dta to song.ini.")
    ap.add_argument("files", nargs="*", help=".dta files, or folders containing them")
    ap.add_argument("-o", "--out", type=Path, help="output folder (default: next to each .dta)")
    ap.add_argument("--cli", action="store_true", help="run without a window")
    args = ap.parse_args()
    if not args.cli:
        return run_gui(args.files, args.out)
    if not args.files:
        ap.error("--cli needs at least one file")
    failed = False
    for path in expand(args.files):
        try:
            written, warnings = convert_file(path, args.out)
            for p in written:
                print(f"{path.name} -> {p}")
            for w in warnings:
                print(f"  warning: {w}")
        except (ConvertError, OSError) as e:
            failed = True
            print(f"{path.name}: {e}", file=sys.stderr)
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
