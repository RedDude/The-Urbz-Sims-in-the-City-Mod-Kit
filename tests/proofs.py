#!/usr/bin/env python3
"""Regression proofs: build test mods and check, in the emulator, that each one does
what the docs claim. Every claim in docs/systems.md marked "Proven" has a proof here.

  python tests/proofs.py              run all (about an hour; never two runs at once)
  python tests/proofs.py NAME ...     run some (names: python tests/proofs.py --list)

Needs project/ (extracted from your ROM), py-desmume, and LLVM (clang, ld.lld) for the
proofs that compile C. Test mods live in tests/mods/; data files that would come from the
game (asset bytes) are generated here at run time, so nothing from the ROM is committed.
Built ROMs go to build/proofs/. Exit code 1 if any proof fails.
"""
import glob, json, os, random, re, shutil, struct, subprocess, sys, tempfile

TESTS = os.path.dirname(os.path.abspath(__file__))
KIT = os.path.dirname(TESTS)
sys.path.insert(0, KIT); sys.path.insert(0, os.path.join(KIT, 'kit'))
sys.path.insert(0, os.path.join(KIT, 'verify'))
PROJ = os.path.join(KIT, 'project')
OUT = os.path.join(KIT, 'build', 'proofs')
VERIFY = [sys.executable, os.path.join(KIT, 'verify', 'urbz_verify.py')]
CODE_BASE = 0x0214DE20


# ---------------------------------------------------------------- helpers

def build(name, mods):
    """Build a ROM from test mods (names under tests/mods, or paths). Returns (rom, log)."""
    import urbz_build
    os.makedirs(OUT, exist_ok=True)
    dirs = [m if os.path.isabs(m) else os.path.join(TESTS, 'mods', m) for m in mods]
    for d in dirs:
        cdir = os.path.join(d, 'code')
        if os.path.isdir(cdir) and any(f.endswith('.c') for f in os.listdir(cdir)):
            run([sys.executable, os.path.join(KIT, 'kit', 'urbz_patch.py'), 'build', '--dir', d])
    rom = os.path.join(OUT, name + '.nds')
    import io, contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        sha = urbz_build.build(PROJ, rom, dirs)
    return rom, buf.getvalue(), sha


def run(cmd, timeout=900):
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if p.returncode:
        raise RuntimeError('%s failed:\n%s%s' % (' '.join(cmd[:3]), p.stdout[-2000:], p.stderr[-2000:]))
    return p.stdout


def ram(rom, frames, *reads, pokes=(), script=None, start=('--city',)):
    """{ADDR:LEN -> bytes} after `frames` frames from the build's city state."""
    cmd = VERIFY + ['ram', rom] + list(start) + ['--frames', str(frames)]
    for p in pokes:
        cmd += ['--poke', p]
    if script:
        cmd += ['--script', script]
    for r in reads:
        cmd += ['--read', r]
    out = {}
    for line in run(cmd).splitlines():
        if ' = ' in line and ':' in line.split(' = ')[0]:
            k, v = line.split(' = ')
            out[k.strip()] = bytes.fromhex(v.strip())
    return out


def find_magic(rom, frames, magic, size):
    """Read `size` bytes of a code mod's struct that starts with the u32 `magic`."""
    r = ram(rom, frames, '0x%08X:0x10000' % CODE_BASE)['0x%08X:0x10000' % CODE_BASE]
    i = r.find(struct.pack('<I', magic))
    if i < 0:
        raise RuntimeError('magic %08x not found in the code region' % magic)
    return r[i:i + size], CODE_BASE + i


HEAP_SCAN = '0x0214DE20:0x70000'   # code region + the start of the heap (the entity pool moves with the code)


def people_in(mem, base=0x0214DE20):
    """Character ids of the people (entity type 7) in a RAM dump that starts at base."""
    out = set()
    for k in range(0, len(mem) - 0x148, 4):
        t, i = struct.unpack_from('<HH', mem, k + 8)
        if t == 7 and 31 <= i < 80 and struct.unpack_from('<H', mem, k + 0x146)[0] == i:
            out.add(i)
    return sorted(out)


def s824(b, i):
    return struct.unpack_from('<i', b, 4 * i)[0] / 16777216.0


def new_mod(name):
    d = os.path.join(tempfile.mkdtemp(prefix='urbz-proof-'), name)
    os.makedirs(d)
    return d


# ---------------------------------------------------------------- proofs

def p_vanilla():
    rom, log, sha = build('vanilla', [])
    m = json.load(open(os.path.join(PROJ, 'manifest.json')))
    return sha == m['source_sha1'], 'sha1 %s' % sha


def p_clock_speed():
    rom, _, _ = build('clock-speed', [os.path.join(TESTS, 'mods', 'clock-speed')])
    a = ram(rom, 1, '0x0214112C:6')['0x0214112C:6']
    b = ram(rom, 61, '0x0214112C:6')['0x0214112C:6']
    secs = lambda t: t[2] * 3600 + t[3] * 60 + t[4] + t[5] / 30
    d = secs(b) - secs(a)
    return abs(d - 45) < 1, 'clock advanced %.1f s in 60 frames (expect 45; original 90)' % d


def p_hooks_wrap_call():
    rom, _, _ = build('hello', ['hello'])
    a, _ = find_magic(rom, 1, 0x4F4C4548, 18)
    b, _ = find_magic(rom, 61, 0x4F4C4548, 18)
    t0, c0 = struct.unpack_from('<II', a, 4)
    t1, c1 = struct.unpack_from('<II', b, 4)
    clock = ram(rom, 61, '0x0214112C:6')['0x0214112C:6']
    ok = t1 - t0 == 30 and c1 - c0 == 30 and b[12:18] == clock
    return ok, 'wrap ticks +%d, call count +%d per 60 frames; copied clock == game clock: %s' % (
        t1 - t0, c1 - c0, b[12:18] == clock)


def p_hooks_thumb():
    rom, _, _ = build('thumbtest', ['thumbtest'])
    a, _ = find_magic(rom, 1, 0x424D5554, 8)
    b, _ = find_magic(rom, 61, 0x424D5554, 8)
    d = struct.unpack_from('<I', b, 4)[0] - struct.unpack_from('<I', a, 4)[0]
    return d == 30, 'ARM call -> Thumb function ran %d times in 60 frames (expect 30)' % d


def p_hooks_jump():
    rom, _, _ = build('jtest', ['jtest'])
    bars = ram(rom, 30, '0x02141CA8:8')['0x02141CA8:8']
    return bars == bytes([100] * 8), 'HUD need values with motive_get replaced: %s' % list(bars)


def p_relayout():
    rom, log, _ = build('relayout', ['hello', 'bigtest'])
    h = open(rom, 'rb').read(0x200)
    arm7 = struct.unpack_from('<I', h, 0x30)[0]
    big, _ = find_magic(rom, 61, 0x47494221, 12)
    heap = struct.unpack_from('<I', ram(rom, 1, '0x02142008:4')['0x02142008:4'])[0]
    smoke = subprocess.run(VERIFY + ['smoke', rom], capture_output=True, text=True).stdout
    ok = arm7 > 0x1000000 and struct.unpack_from('<I', big, 8)[0] == 6 and 'SMOKE PASS' in smoke
    return ok, 'arm7 moved to %#x; big mod sum %d; heap starts %#x; %s' % (
        arm7, struct.unpack_from('<I', big, 8)[0], heap, 'smoke PASS' if 'SMOKE PASS' in smoke else 'smoke FAIL')


def p_needs_decay():
    rom, _, _ = build('slow-hunger', ['slow-hunger'])
    unfreeze = ['0x02141c30=00']
    a = ram(rom, 1, '0x02141204:8', pokes=unfreeze)['0x02141204:8']
    b = ram(rom, 1201, '0x02141204:8', pokes=unfreeze)['0x02141204:8']
    dh, dy = s824(a, 0) - s824(b, 0), s824(a, 1) - s824(b, 1)
    return abs(dh - 1.389) < 0.05 and abs(dy - 1.667) < 0.05, \
        'over 600 ticks: hunger -%.3f (expect -1.389, half), hygiene -%.3f (expect -1.667)' % (dh, dy)


def p_action_effect():
    rom, _, _ = build('accident', ['accident-test'])
    b = ram(rom, 241, '0x02141218:4', pokes=['0x02141c30=00', '0x02141218=00000000'])['0x02141218:4']
    v = s824(b, 0)
    return abs(v - 49.6) < 1.5, 'bladder after the accident: %.1f (expect ~49.6; original ~99.6)' % v


def p_lz77_repack():
    mod = new_mod('lz-proof')
    shutil.copytree(os.path.join(TESTS, 'mods', 'lz-proof', 'code'), os.path.join(mod, 'code'))
    random.seed(7)
    data = bytes(random.randrange(256) for _ in range(32))      # incompressible: the stream grows
    os.makedirs(os.path.join(mod, 'unpacked', '00150'))
    open(os.path.join(mod, 'unpacked', '00150', '000274.bin'), 'wb').write(data)
    rom, log, _ = build('lz-proof', [mod])
    s, _ = find_magic(rom, 4, 0x50525A4C, 12 + 64)
    state, size = struct.unpack_from('<II', s, 4)
    got = s[12:12 + size]
    return state == 4 and got == data and 'grew' in log, \
        'game decoded %d bytes, equal to our chunk: %s; build: %s' % (size, got == data, 'grew' in log)


def p_npc_schedule_hook():
    rom, _, _ = build('npc-visit', [os.path.join(TESTS, 'mods', 'npc-visit')])
    s, _ = find_magic(rom, 300, 0x54495356, 8)
    answered = struct.unpack_from('<I', s, 4)[0]
    found = 31 in people_in(ram(rom, 300, HEAP_SCAN)[HEAP_SCAN])
    return answered > 0 and found, \
        'schedule hook answered %d time(s); Bayou Boo (type 7, id 31) in the entity pool: %s' % (
            answered, found)


# ---------------------------------------------------------------- Phase 5: mod platform

CORE_MAGIC = 0x45524F43          # 'CORE': the mod core's state (code/core/core.h)
TABLE_ROW = 80


def core_request(rom, index, on):
    """--poke that asks the mod core to switch mod `index` on/off at the next tick."""
    _, addr = find_magic(rom, 1, CORE_MAGIC, 8)
    return '0x%08X=%s' % (addr + 4, struct.pack('<I', 0x80000000 | on << 8 | index).hex())


def table_on(rom, frames, index, pokes=()):
    """The switch byte of mod `index` in the mod table (0x0214DE20)."""
    a = CODE_BASE + 32 + TABLE_ROW * index + 28
    return ram(rom, frames, '0x%08X:1' % a, pokes=pokes)['0x%08X:1' % a][0]


def p_toggle_call():
    """A call hook (npc-visit) switched off in-game: the game's own schedule answers again."""
    rom, _, _ = build('toggle-call', [os.path.join(TESTS, 'mods', 'npc-visit')])
    reg = '0x%08X:0x10000' % CODE_BASE

    def answered(region):
        i = region.find(struct.pack('<I', 0x54495356))
        return struct.unpack_from('<I', region, i + 4)[0]

    def run(pokes):
        early = answered(ram(rom, 30, reg, pokes=pokes)[reg])
        r = ram(rom, 330, HEAP_SCAN, pokes=pokes)[HEAP_SCAN]
        region = r[:0x8000]
        return answered(region) - early, 31 in people_in(r), region[32 + 28]
    on = run(())
    off = run((core_request(rom, 0, 0),))
    ok = on[0] > 0 and on[1] and on[2] == 1 and off[0] == 0 and not off[1] and off[2] == 0
    return ok, 'on: hook answered %d time(s) in 300 frames, Bayou Boo present %s; switched off: answered %d, ' \
        'present %s, switch byte %d' % (on[0], on[1], off[0], off[1], off[2])


def p_toggle_data():
    """A data hook (clock-speed) switched off and on in-game: the core restores and re-applies the bytes."""
    rom, _, _ = build('toggle-data', [os.path.join(TESTS, 'mods', 'clock-speed')])
    secs = lambda t: t[2] * 3600 + t[3] * 60 + t[4] + t[5] / 30

    def rate(pokes):
        a = ram(rom, 2, '0x0214112C:6', pokes=pokes)['0x0214112C:6']
        r = ram(rom, 62, '0x0214112C:6', '0x02113B60:2', pokes=pokes)
        return secs(r['0x0214112C:6']) - secs(a), r['0x02113B60:2'].hex()
    on = rate(())
    req_off = core_request(rom, 0, 0)
    off = rate((req_off,))
    ok = abs(on[0] - 45) < 1 and on[1] == '010f' and abs(off[0] - 90) < 1 and off[1] == '0300'
    return ok, 'on: %.1f s per 60 frames, table %s; switched off: %.1f s, table %s (original 90 s, 0300)' % (
        on[0], on[1], off[0], off[1])


SAVEGAME = os.path.join(KIT, 'verify', 'scripts', 'savegame.json')
LOADGAME = os.path.join(KIT, 'verify', 'scripts', 'loadgame.json')


def play_export(rom, name, start, script, pokes=()):
    """Run an input script and export the cartridge save memory -> path of the .sav."""
    os.makedirs(OUT, exist_ok=True)
    sav = os.path.join(OUT, name + '.sav')
    cmd = VERIFY + ['play', rom] + list(start) + ['--script', script, '--save',
                                                  os.path.join(OUT, name + '.dst'), '--export-sav', sav]
    for p in pokes:
        cmd += ['--poke', p]
    run(cmd)
    return sav


def with_switches(sav, out, entries):
    """Copy of a .sav with a switch record [(mod folder name, on)] at 0x1FE0 (as the core writes it)."""
    from urbz_code import name_hash
    buf = bytearray(open(sav, 'rb').read())
    rec = bytearray(b'\xff' * 32)
    rec[0:6] = b'MODS' + bytes([1, len(entries)])
    for k, (name, on) in enumerate(entries):
        struct.pack_into('<H', rec, 8 + 2 * k, (name_hash(name) & 0x7FFF) | (0x8000 if on else 0))
    struct.pack_into('<H', rec, 6, sum(rec[8:]) & 0xFFFF)
    buf[0x1FE0:0x2000] = rec
    open(out, 'wb').write(buf)
    return out


def probe_state(rom, start, frames, script=None):
    """save-probe's counters after a run: dict."""
    reg = '0x%08X:0x10000' % CODE_BASE
    r = ram(rom, frames, reg, '0x02141FEC:4', '0x0214112C:6', start=start, script=script)
    b = r[reg]
    i = b.find(struct.pack('<I', 0x52505653))
    names = 'magic minutes saves loads fresh last_loaded boots enables disables ticks'.split()
    st = dict(zip(names, struct.unpack_from('<10I', b, i))) if i >= 0 else {}
    st['area'] = struct.unpack('<I', r['0x02141FEC:4'])[0]
    st['clock'] = r['0x0214112C:6']
    return st


def p_save_block():
    """Per-mod save data: written after the game's data, read back after power-off, defaults on a
    vanilla save, ignored by a vanilla build, and kept unchanged while the mod is switched off."""
    import urbz_save
    from urbz_code import name_hash
    rom, _, _ = build('save-block', ['save-probe'])
    van, _, _ = build('vanilla', [])
    h = name_hash('save-probe')
    fresh = probe_state(rom, ['--city'], 1)                       # city.sav is a vanilla save
    s1 = play_export(rom, 'save-block-1', ['--city'], SAVEGAME)
    buf = open(s1, 'rb').read()
    blk = urbz_save.mod_block(buf[0x20:0x20 + urbz_save.SLOT_SIZE]) or []
    mine = [d for hh, d in blk if hh == h]
    saved = struct.unpack_from('<I', mine[0], 4)[0] if mine and mine[0][:4] == b'PRB1' else None
    valid = urbz_save.slot_valid(bytearray(buf), 0)
    back = probe_state(rom, ['--sav', s1], 30, LOADGAME)           # power-off, boot, Load-an-Urb
    vback = probe_state(van, ['--sav', s1], 30, LOADGAME)          # a build without mods
    off_sav = with_switches(s1, os.path.join(OUT, 'save-block-off.sav'), [('save-probe', False)])
    s2 = play_export(rom, 'save-block-2', ['--sav', off_sav], LOADGAME)
    s3 = play_export(rom, 'save-block-3', ['--state', os.path.join(OUT, 'save-block-2.dst')], SAVEGAME)
    blk3 = urbz_save.mod_block(open(s3, 'rb').read()[0x20:0x20 + urbz_save.SLOT_SIZE]) or []
    kept = [d for hh, d in blk3 if hh == h]
    ok = (fresh.get('fresh') == 1 and fresh.get('loads') == 0 and saved and valid
          and back.get('loads') == 1 and back.get('last_loaded') == saved
          and vback['area'] == back['area'] != 82 and vback['clock'][:3] == back['clock'][:3]
          and kept == mine)
    return ok, ('vanilla save -> fresh %s; block %s, minutes %s, slot checksum %s; reloaded: loads %s, '
                'value %s; vanilla build loads it: area %d (modded %d); switched off and saved again: '
                'block kept unchanged %s') % (fresh.get('fresh'), [(hex(x), len(d)) for x, d in blk], saved,
                                            'OK' if valid else 'BAD', back.get('loads'), back.get('last_loaded'),
                                            vback['area'], back['area'], kept == mine)


def p_switch_persist():
    """A switch changed in the game is written to save memory at once and holds after power-off
    (checked at the title screen, before any game is loaded)."""
    import urbz_save, tempfile
    rom, _, _ = build('switch-persist', [os.path.join(TESTS, 'mods', 'npc-visit'),
                                         os.path.join(TESTS, 'mods', 'clock-speed')])
    wait = os.path.join(tempfile.mkdtemp(prefix='urbz-proof-'), 'wait.json')
    json.dump([['wait', 60]], open(wait, 'w'))
    sav = play_export(rom, 'switch-persist', ['--city'], wait, pokes=[core_request(rom, 1, 0)])
    rec = urbz_save.switch_record(bytearray(open(sav, 'rb').read()))
    from urbz_code import name_hash
    want = [(name_hash('npc-visit') & 0x7FFF, 1), (name_hash('clock-speed') & 0x7FFF, 0)]
    on_bytes = '0x%08X:%d' % (CODE_BASE + 32 + 28, TABLE_ROW + 1)
    r = ram(rom, 1700, on_bytes, '0x02113B60:2', start=['--sav', sav])
    b = r[on_bytes]
    ok = rec == want and b[0] == 1 and b[TABLE_ROW] == 0 and r['0x02113B60:2'] == b'\x03\x00'
    return ok, 'record in save memory: %s; after power-off at the title: npc-visit on=%d, clock-speed on=%d, ' \
        'clock table %s (original 0300)' % (rec, b[0], b[TABLE_ROW], r['0x02113B60:2'].hex())


def p_mods_page():
    """The Mods button on Options and the Mods page, driven with real touches: switching
    clock-speed off there restores the clock, and the switch holds after power-off."""
    import shutil, tempfile
    rom, _, _ = build('mods-page', [os.path.join(TESTS, 'mods', 'npc-visit'),
                                    os.path.join(TESTS, 'mods', 'clock-speed')])
    script = os.path.join(tempfile.mkdtemp(prefix='urbz-proof-'), 'mods.json')
    json.dump([['wait', 30], ['touch', 128, 180, 8], ['wait', 60], ['shot', 'options'],
               ['touch', 61, 120, 8], ['wait', 60], ['shot', 'mods-page'],
               ['touch', 192, 28, 8], ['wait', 60], ['shot', 'clock-speed-off']], open(script, 'w'))
    sav = play_export(rom, 'mods-page', ['--city'], script)
    shots = sorted(glob.glob(os.path.join(KIT, 'verify', 'evidence', '*-play')))[-1]
    for n in ('options', 'mods-page', 'clock-speed-off'):
        shutil.copy(os.path.join(shots, 'play_%s.png' % n), os.path.join(OUT, 'mods-page-%s.png' % n))
    on = '0x%08X:%d' % (CODE_BASE + 32 + 28, TABLE_ROW + 1)
    r = ram(rom, 1, on, '0x02113B60:2', start=['--state', os.path.join(OUT, 'mods-page.dst')])
    after = ram(rom, 1700, on, '0x02113B60:2', start=['--sav', sav])       # power-off, title screen
    ok = (r[on][0] == 1 and r[on][TABLE_ROW] == 0 and r['0x02113B60:2'] == b'\x03\x00'
          and after[on][TABLE_ROW] == 0 and after['0x02113B60:2'] == b'\x03\x00')
    return ok, 'after tapping Options > Mods > clock-speed: npc-visit on=%d, clock-speed on=%d, clock table %s; ' \
        'after power-off: clock-speed on=%d, table %s; screenshots build/proofs/mods-page-*.png' % (
            r[on][0], r[on][TABLE_ROW], r['0x02113B60:2'].hex(), after[on][TABLE_ROW], after['0x02113B60:2'].hex())


# ---------------------------------------------------------------- Phase 5: NPC Life

NPCL_MAGIC = 0x4C43504E          # 'NPCL': mods/npc-life/code/main.c
FOOD_KINDS = 1                   # places.json "food"
KRIS = 45


def npc_life_rom(name, extra=()):
    return build(name, [os.path.join(KIT, 'mods', 'npc-life')] + list(extra))[0]


def sim_plans(region, sim_addr):
    """The live timetables in RAM (sim_t: 36 pointers to the original timetables, then plan[36][168])."""
    so = sim_addr - CODE_BASE + 4 * 36
    return [region[so + 168 * c:so + 168 * (c + 1)] for c in range(36)]


def npcl(region):
    i = region.find(struct.pack('<I', NPCL_MAGIC))
    if i < 0:
        raise RuntimeError('NPC Life state not found')
    return dict(zip('magic attached plans minutes week visits sim'.split(), struct.unpack_from('<7I', region, i)))


def misplaced(plans, tables):
    """(person, slot) where the live timetable differs from the original one in an hour the original
    game does not have them out of town: there they would go missing."""
    return [(c, k) for c in range(36) if tables[c] for k in range(168)
            if tables[c][k] != 82 and plans[c][k] != tables[c][k]]


def orig_timetables():
    import ndspy.rom
    a9 = ndspy.rom.NintendoDSRom.fromFile(os.path.join(PROJ, 'base.nds')).arm9
    out = []
    for c in range(36):
        p = struct.unpack_from('<I', a9, 0x020E4FD8 + 4 * c - 0x02000000)[0]
        out.append(a9[p - 0x02000000:p - 0x02000000 + 168] if p else None)
    return out


def snapshots(rom, start_save, steps, every, ranges, pokes=(), goto=None, pokes_at=None):
    """One emulator run from a save's city state: RAM ranges every `every` frames.
    goto = an area to load first (through the game's own loader, after the pokes);
    pokes_at = {k: [pokes]}: written just before the wait that leads to snapshot k."""
    sys.path.insert(0, os.path.join(KIT, 'verify'))
    import urbz_verify as V
    out = tempfile.mkdtemp(prefix='urbz-snaps-')
    script = []
    for k in range(steps):
        script += [['poke', p] for p in (pokes_at or {}).get(k, [])]
        script += [['wait', every], ['shot', 's%02d' % k]]
    job = {'rom': os.path.abspath(rom), 'out': out, 'tag': 'snap',
           'state': V.city_state(os.path.abspath(rom), None, start_save), 'script': script,
           'snap': list(ranges), 'poke': list(pokes)}
    if goto is not None:
        pts = json.load(open(V.AREAS_JSON))['areas'][goto]['entry_points']
        job['goto'] = (goto, pts[0]['id'] if pts else 0)
    res = V.run_child(job, timeout=3000)
    return [[open(f, 'rb').read() for f in files] for _, files in res['snaps']], out


def p_npc_new_seats():
    """Extra seats (mods/npc-life/seats.json, urbz_seats.py): chairs only drawn into a place become real seats.
    Built into Cafe Z-Bach's area file at build time (two booth benches and a sofa, as Invisible Park Benches,
    134). Checked with NPC Life over 3.5 game hours in the café: the three benches are in its object list where
    seats.json puts them, and townspeople sit on them (build/proofs/npc-new-seats.png: the café at the first
    snapshot of each, wherever the camera is; research/areas/seat_probe.py shows the sitters close up)."""
    from PIL import Image
    rom, log = build('npc-new-seats', [os.path.join(KIT, 'mods', 'npc-life')])[:2]
    line = [l for l in log.splitlines() if l.startswith('seats:')]
    want = json.load(open(os.path.join(KIT, 'mods', 'npc-life', 'seats.json')))['areas']['42']
    mems, out = _area_snaps(rom, 'cafe', 42, 80, 150)
    rd = lambda mem, a, k: mem[a - 0x02100000:a - 0x02100000 + k]
    benches, spots, first = set(), {}, {}
    for n, mem in enumerate(mems):
        node = struct.unpack('<I', rd(mem, 0x0214490C, 4))[0]          # the place's objects
        while node and 0x02100000 <= node < 0x02200000:
            num, ent = struct.unpack('<H', rd(mem, node + 8, 2))[0], struct.unpack('<I', rd(mem, node + 0x24, 4))[0]
            if num == 134 and 0x02100000 <= ent < 0x02200000:
                benches.add(tuple(v >> 16 for v in struct.unpack('<ii', rd(mem, ent + 0x18, 8))))
            node = struct.unpack('<I', rd(mem, node, 4))[0]
        e = struct.unpack('<I', rd(mem, 0x02121AF0, 4))[0]
        while e and 0x02100000 <= e < 0x02200000:
            t, who = struct.unpack('<HH', rd(mem, e + 8, 4))
            if t == 7 and rd(mem, e + 0x104, 1)[0] == 0x11 and rd(mem, e + 0xC7, 1)[0] in (0x6C, 0x6D) and benches:
                x, y = (v >> 16 for v in struct.unpack('<ii', rd(mem, e + 0x18, 8)))
                b = min(benches, key=lambda p: abs(p[0] - x) + abs(p[1] - y))
                if abs(b[0] - x) + abs(b[1] - y) < 80:                 # (a bench seats 42-63 px to its side)
                    spots.setdefault(b, set()).add(who)
                    first.setdefault(b, n)
            e = struct.unpack('<I', rd(mem, e, 4))[0]
    shots = [Image.open(os.path.join(out, 'snap_s%02d.png' % n)).crop((0, 0, 256, 160)) for n in sorted(first.values())]
    if shots:
        sheet = Image.new('RGB', (256 * len(shots), 160))
        for i, im in enumerate(shots):
            sheet.paste(im, (256 * i, 0))
        sheet.resize((sheet.width * 2, 320), Image.NEAREST).save(os.path.join(OUT, 'npc-new-seats.png'))
    names = A_names()
    ok = bool(line) and len(benches) == len(want) and len(spots) >= 1
    return ok, '%s; benches in the cafe: %s; sat on: %s; build/proofs/npc-new-seats.png' % (
        line[0] if line else 'no seats line', sorted(benches),
        '; '.join('%s by %s' % (b, ', '.join(names[w].split()[0] for w in sorted(ws))) for b, ws in sorted(spots.items())) or 'none')


def A_names():
    import urbz_anims as A
    return A.names()


def p_npc_pose_gallery(save=None):
    """The borrowed poses in the game itself (tests/mods/pose-gallery: poses.json copied from NPC Life, and a
    little code that brings six townspeople at a time into Urbania Park, stands them in a row by you and plays
    one animation on all of them). Each of the 36 is seen; screenshots of every group, 3 gestures, eat, sit,
    toilet, shower, sleep, front and back: build/proofs/npc-pose-gallery-<first id>.png (Lincoln, 47, eats in
    his wheelchair)."""
    sys.path.insert(0, os.path.join(KIT, 'verify'))
    import urbz_verify as V
    from PIL import Image
    rom, log = build('npc-pose-gallery', ['pose-gallery'])[:2]
    save = save or os.environ.get('GALLERY_SAVE', 'urbania')
    state = V.city_state(os.path.abspath(rom), None, save)
    out = tempfile.mkdtemp(prefix='urbz-proof-')            # where the mod's code (and its struct) landed
    res = V.run_child({'rom': os.path.abspath(rom), 'out': out, 'tag': 'snap', 'script': [['wait', 10], ['shot', 'x']],
                       'poke': [], 'state': state, 'snap': ['0x02100000:0x100000']}, timeout=600)
    mem = open(res['snaps'][0][1][0], 'rb').read()
    k = mem.find(struct.pack('<II', 0x594C4147, 0xFFFFFFFF))   # 'GALY', off
    if k < 0:
        return False, "the gallery's struct isn't in RAM"
    g = 0x02100000 + k
    here = struct.unpack('<I', mem[0x41FEC:0x41FF0])[0]       # current_area 0x02141FEC
    anims = [0x87, 0x78, 0xDB, 0x41, 0x6B, 0x7B, 0x69, 0x21]
    seen, sheets = set(), []
    for lo in [int(v) for v in os.environ['GALLERY_LO'].split(',')] if os.environ.get('GALLERY_LO') else range(31, 67, 6):
        hi = min(66, lo + int(os.environ.get('GALLERY_N', 6)) - 1)
        out = tempfile.mkdtemp(prefix='urbz-proof-')
        script = [['wait', 500], ['press', 'B', 4], ['wait', 300], ['press', 'B', 4], ['wait', 60],
                  ['poke', '0x%08X=%s' % (g + 4, struct.pack('<IBBBB', here, lo, hi, 4, 3).hex())],
                  ['wait', 2700], ['shot', 'arrived']]
        for k, a in enumerate(anims):
            for d, dy in ((3, 40), (7, 40)):
                script += [['poke', '0x%08X=%s' % (g + 10, struct.pack('<BB', a, d).hex())], ['wait', 40],
                           ['shot', 'a%02d_%d' % (k, d)]]
        job = {'rom': os.path.abspath(rom), 'out': out, 'tag': 'snap', 'script': script, 'poke': [],
               'state': state, 'snap': ['0x02100000:0x100000']}
        res = V.run_child(job, timeout=3000)
        for _, files in res['snaps'][1:]:
            mem = open(files[0], 'rb').read()
            rd = lambda a, k: mem[a - 0x02100000:a - 0x02100000 + k]
            e = struct.unpack('<I', rd(0x02121AF0, 4))[0]
            while e and 0x02100000 <= e < 0x02200000:
                t, who = struct.unpack('<HH', rd(e + 8, 4))
                if t == 7 and lo <= who <= hi:
                    seen.add(who)
                e = struct.unpack('<I', rd(e, 4))[0]
        shots = [Image.open(os.path.join(out, 'snap_a%02d_%d.png' % (k, d))).crop((0, 50, 256, 160))
                 for k in range(len(anims)) for d in (3, 7)]
        sheet = Image.new('RGB', (256 * 2, 110 * 8))
        for i, im in enumerate(shots):
            sheet.paste(im, ((i % 2) * 256, (i // 2) * 110))
        sheet = sheet.resize((sheet.width * 2, sheet.height * 2), Image.NEAREST)
        path = os.path.join(OUT, 'npc-pose-gallery-%d.png' % lo)
        sheet.save(path)
        sheets.append(path)
    ok = len(seen) == 36
    return ok, 'people seen standing in a row: %d of 36 (missing: %s); %s' % (
        len(seen), sorted(set(range(31, 67)) - seen) or 'none', ', '.join(os.path.basename(p) for p in sheets))


def p_npc_life_days():
    """Three game days with NPC Life (fast clock: a game minute per tick): the live timetables keep everyone
    where the original game puts them, out-of-town daytime hours become visits, and the routines follow
    the game's week."""
    rom = npc_life_rom('npc-life-days', [os.path.join(TESTS, 'mods', 'fast-clock')])
    snaps, _ = snapshots(rom, 'lobby', 12, 750, ['0x%08X:0x10000' % CODE_BASE, '0x0214112C:6'])
    tables = orig_timetables()
    first, last = npcl(snaps[0][0]), npcl(snaps[-1][0])
    bad = [misplaced(sim_plans(r, first['sim']), tables) for r, _ in snaps]
    plans = sim_plans(snaps[-1][0], first['sim'])
    visits = sum(1 for c in range(36) if tables[c] for k in range(168)
                 if tables[c][k] == 82 and plans[c][k] != 82)
    day0, day1 = struct.unpack_from('<h', snaps[0][1])[0], struct.unpack_from('<h', snaps[-1][1])[0]
    ok = (not any(bad) and visits > 20 and day1 - day0 >= 2 and last['minutes'] >= 2 * 1440
          and last['week'] == day1 // 7)
    return ok, ('%d game minutes followed (day %d -> %d, week %d); people away from where the game puts them: '
                '%d; out-of-town hours turned into visits this week: %d') % (
        last['minutes'], day0, day1, last['week'], sum(len(b) for b in bad), visits)


def walkin_run(rom, pokes=()):
    """From the lobby (Kris's home) at 17:01 Monday: is Kris here at 17:00-18:00, and what the game reads."""
    snaps, out = snapshots(rom, 'lobby', 6, 600, [HEAP_SCAN, '0x0214112C:6', '0x02065924:4'], pokes=pokes)
    res = []
    for mem, clk, lit in snaps:
        res.append({'present': KRIS in people_in(mem), 'hour': clk[2], 'literal': struct.unpack('<I', lit)[0]})
    return res, out


def p_npc_life_stays():
    """Nobody goes missing: at 18:00 Monday the game has Kris on the roof (70), and with NPC Life her live
    timetable says the roof too, so she never turns up in the lobby (her home)."""
    rom = npc_life_rom('npc-life-stays')
    reg = '0x%08X:0x10000' % CODE_BASE
    mem = ram(rom, 1, reg, start=['--from', 'lobby'])[reg]
    live = sim_plans(mem, npcl(mem)['sim'])[KRIS - 31][18 * 7 + 0]
    usual = orig_timetables()[KRIS - 31][18 * 7 + 0]
    res, _ = walkin_run(rom)
    ok = usual == 70 and live == 70 and not any(r['present'] for r in res)
    return ok, 'Kris at 18:00 Monday: the game says area %d, NPC Life says %d; in the lobby: %s' % (
        usual, live, [r['present'] for r in res])


def p_urbz_rom_only():
    """Only the Urbz ROM needed (2026-10-13): with no other Sims games set up (no sources.json), the pets, their
    beds and the More Furniture pieces are drawn from the kit's own models (kit/urbz_models.py), not left with
    the look of the game animal or object they copy. Built with pets + more-furniture: no "keeps the ... art"
    warning, and every one of the 8 pets and 18 objects was rendered from "kit"."""
    import urbz_import
    saved = urbz_import.SOURCES, dict(urbz_import._GAMES)
    urbz_import.SOURCES = os.path.join(tempfile.mkdtemp(prefix='urbz-proof-'), 'sources.json')   # none
    urbz_import._GAMES.clear()
    try:
        rom, log, _ = build('urbz-rom-only', [os.path.join(KIT, 'mods', m) for m in ('pets', 'more-furniture')])
    finally:
        urbz_import.SOURCES = saved[0]
        urbz_import._GAMES.clear()
        urbz_import._GAMES.update(saved[1])
    imports = os.path.join(KIT, 'build', 'imports')
    froms = {}
    for d in os.listdir(imports):
        if d.startswith(('pets-', 'more-furniture-')):
            try:
                froms[d] = json.load(open(os.path.join(imports, d, 'import.json')))['from']
            except (OSError, ValueError, KeyError):
                froms[d] = None
    kept = [l for l in log.splitlines() if 'keeps' in l]
    from_kit = sorted(d for d, f in froms.items() if f == 'kit')
    ok = not kept and len(from_kit) >= 8 + 5 + 13 and all(f == 'kit' for f in froms.values())
    return ok, 'drawn from the kit\'s own models: %d (%s ...); from elsewhere: %s; warnings: %s' % (
        len(from_kit), ', '.join(from_kit[:4]), sorted(d for d, f in froms.items() if f != 'kit') or 'none',
        kept or 'none')

SUE = 58


def sue_in_gym(rom):
    """Day 2 from 4:50 in Waters' Gym (area 64, entry 0, you by the left lift), to 8:00: (minute of day, Sue's
    entity +0x107 or None when she's not here) per snapshot, and the Bug Fixes counters (or None)."""
    clock = struct.pack('<hbbbb', 2, 4, 50, 0, 0).hex()
    snaps, _ = snapshots(rom, 'lobby', 32, 240, ['0x02100000:0x300000'], pokes=['0x0214112C=' + clock], goto=64)
    B, seen = 0x02100000, []
    for (mem,) in snaps:
        rd = lambda a, f='<I': struct.unpack_from(f, mem, a - B)[0]
        e, sue = rd(0x02121AF0), None
        while e and B <= e < B + len(mem):
            if rd(e + 8, '<H') == 7 and rd(e + 10, '<H') == SUE:
                sue = rd(e + 0x107, '<B')
            e = rd(e)
        seen.append((rd(0x0214112E, '<b') * 60 + rd(0x0214112F, '<b'), sue))
    k = mem.find(struct.pack('<I', 0x58494642))                 # 'BFIX'
    return seen, (struct.unpack_from('<3I', mem, k) if k >= 0 else None)


def p_fix_stuck_leaving():
    """Bug Fixes, people who can't get out (mods/bug-fixes, docs/systems.md "Walking out"): the game walks people
    out to a way point, and when that walk fails on screen (you standing at the lift) it puts them back to
    wandering and tries again for ever. Day 2 in Waters' Gym, you by the left lift: Sue Pirnova comes at 5:00 (her
    timetable) and is sent out at 6:00. On the original ROM she is still there at 8:00; with Bug Fixes she is gone
    by 6:50."""
    rom = build('fix-stuck-leaving', [os.path.join(KIT, 'mods', 'bug-fixes')])[0]
    def story(seen):
        came = any(t < 6 * 60 and f is not None for t, f in seen)
        sent = any(t >= 6 * 60 and f is not None and f & 2 for t, f in seen)
        last = max((t for t, f in seen if f is not None), default=0)
        return came, sent, last
    o_came, o_sent, o_last = story(sue_in_gym(os.path.join(PROJ, 'base.nds'))[0])
    seen, counters = sue_in_gym(rom)
    f_came, f_sent, f_last = story(seen)
    end = seen[-1][0]
    ok = o_came and o_sent and o_last == end and f_came and f_sent and f_last < 6 * 60 + 50 and counters[2] >= 1
    return ok, ('original ROM: Sue came: %s, sent out: %s, last seen %d:%02d (the run ends %d:%02d); with Bug Fixes: '
                'came: %s, sent out: %s, last seen %d:%02d, let out: %d') % (
        o_came, o_sent, o_last // 60, o_last % 60, end // 60, end % 60, f_came, f_sent, f_last // 60, f_last % 60,
        counters[2])

TRASH_PICKED, AREA_NOW, URBANIA_PARK = 0x02141B48, 0x02141FEC, 19


def bug_fixes_set(trash):
    """A copy of mods/bug-fixes with its "trash" setting (settings.json) set; the build writes it into the code.
    Named apart from bug-fixes, so your own tuning of the mod doesn't apply."""
    mod = os.path.join(OUT, 'mods', 'bug-fixes-' + trash)
    shutil.rmtree(mod, ignore_errors=True)
    shutil.copytree(os.path.join(KIT, 'mods', 'bug-fixes'), mod)
    sp = os.path.join(mod, 'settings.json')
    s = json.load(open(sp, encoding='utf-8'))
    s['settings']['trash']['value'] = trash
    json.dump(s, open(sp, 'w', encoding='utf-8'))
    return mod


def trash_in_park(rom, goal_done=False):
    """Urbania Park from urbania.sav with trash_picked poked to 101 and every collectible slot marked as rolled and
    spawned today (game_state+0xA18..0xA27), so chance plays no part. After 1 s the park is loaded again through the
    game's own loader. Returns (trash_picked after 1 s, area, {kind: piles} in the world list after the reload)."""
    entry = json.load(open(os.path.join(KIT, 'docs', 'data', 'areas.json')))['areas'][URBANIA_PARK]['entry_points']
    goto = ['0x027C009C=81000000', '0x027C00A0=00000000', '0x027C00A4=%s' % struct.pack('<I', URBANIA_PARK).hex(),
            '0x02141C28=%02x' % (entry[0]['id'] if entry else 0)]
    pokes = ['0x02141B38=' + 'ff' * 16, '0x%08X=65' % TRASH_PICKED]
    if goal_done:
        pokes.append('0x02141AC7=01')                                     # goal (5,2) sub-goal 2 done: the Artsies' trash
    snaps, _ = snapshots(rom, 'urbania', 2, 30 if goal_done else 450, ['0x%08X:1' % TRASH_PICKED,
                           '0x%08X:4' % AREA_NOW, '0x02121AF0:4', HEAP_SCAN], pokes=pokes, pokes_at={1: goto})
    base = int(HEAP_SCAN.split(':')[0], 16)
    picked, area, head, heap = snaps[-1]
    kinds, e, n = {}, struct.unpack('<I', head)[0], 0
    while e and base <= e < base + len(heap) - 0x148 and n < 500:
        t, k = struct.unpack_from('<HH', heap, e - base + 8)
        if t == 16:
            kinds[k] = kinds.get(k, 0) + 1
        e, n = struct.unpack_from('<I', heap, e - base)[0], n + 1
    return snaps[0][0][0], struct.unpack('<I', area)[0], kinds


def p_fix_trash():
    """Bug Fixes, trash that stops coming back, setting "keep-coming" (mods/bug-fixes, docs/systems.md "Collectibles
    and the trash bug"):
    every pile of trash picked up adds 1 to trash_picked (saved), and over 100 the game never makes trash again, but
    the Artsies' "Recycle 100 piles of trash" only counts trash sold after they give you the challenge. Urbania Park
    has 7 trash records and 3 others (cans, a licence plate). With trash_picked at 101 and every slot due today, the
    original ROM makes no trash after a reload; with Bug Fixes the count goes back to 100 and all 7 piles are there.
    With the Artsies' trash goal done, Bug Fixes leaves the count alone (the original game from then on)."""
    rom = build('fix-trash', [bug_fixes_set('keep-coming')])[0]
    o_picked, o_area, o_kinds = trash_in_park(os.path.join(PROJ, 'base.nds'))
    f_picked, f_area, f_kinds = trash_in_park(rom)
    d_picked = trash_in_park(rom, goal_done=True)[0]
    others = lambda k: sum(v for kind, v in k.items() if kind)
    ok = (o_area == f_area == URBANIA_PARK and o_picked == 101 and o_kinds.get(0, 0) == 0 and others(o_kinds) == 3
          and f_picked == 100 and f_kinds.get(0, 0) == 7 and others(f_kinds) == 3 and d_picked == 101)
    return ok, ('trash_picked 101, Urbania Park loaded again. Original ROM: count stays %d, collectibles by kind %s '
                '(area %d); with Bug Fixes: count %d, collectibles %s (area %d); goal done: count stays %d') % (
        o_picked, dict(sorted(o_kinds.items())), o_area, f_picked, dict(sorted(f_kinds.items())), f_area, d_picked)



ARTSIE_SOLD, TRASH_HELD, TRASH_SHOWN, TRASH_DONE = 0x0214126A, 0x0214125C, 0x02141AC6, 0x02141AC7


def trash_goal(rom, picked, held):
    """From urbania.sav with the Artsies' trash sub-goal (5,2,2) shown and not done, trash_picked = picked and
    `held` piles in Pockets: (goal's count, sub-goal done, trash_picked) after 2 s."""
    pokes = ['0x%08X=%02x' % (TRASH_PICKED, picked), '0x%08X=%02x' % (TRASH_HELD, held),
             '0x%08X=00' % ARTSIE_SOLD, '0x%08X=0100' % TRASH_SHOWN]
    r = ram(rom, 60, '0x%08X:1' % ARTSIE_SOLD, '0x%08X:1' % TRASH_DONE, '0x%08X:1' % TRASH_PICKED,
            pokes=pokes, start=['--from', 'urbania'])
    return r['0x%08X:1' % ARTSIE_SOLD][0], r['0x%08X:1' % TRASH_DONE][0], r['0x%08X:1' % TRASH_PICKED][0]


def p_fix_trash_sold():
    """Bug Fixes' trash fix as shipped (settings.json "trash": "count-sold"; the other choice is proof fix-trash):
    the Artsies' "Recycle 100 piles of trash" also counts trash sold before they asked, worked out from what the
    game saves (piles ever picked up minus piles held). Challenge given, 101 picked up and none held: the original
    ROM leaves the goal at 0; with the setting the goal is done. 101 picked up, 30 held: the goal's count is 71,
    not done, and trash_picked is left as it is (this setting doesn't keep trash coming)."""
    rom = build('fix-trash-sold', [bug_fixes_set('count-sold')])[0]
    orig = trash_goal(os.path.join(PROJ, 'base.nds'), 101, 0)
    done = trash_goal(rom, 101, 0)
    part = trash_goal(rom, 101, 30)
    ok = orig == (0, 0, 101) and done[1] == 1 and done[0] >= 100 and part == (71, 0, 101)
    return ok, ('challenge given, 101 piles picked up. Original ROM, none held: count %d, done %d; count-sold, '
                'none held: count %d, done %d; 30 held: count %d, done %d, trash_picked %d') % (
        orig[0], orig[1], done[0], done[1], part[0], part[1], part[2])


GOALS_ARTSIES = [['wait', 30], ['touch', 186, 166], ['wait', 40],   # bottom bar: Goals
                 ['touch', 192, 110], ['wait', 40],                 # Rep Mission (mission 5: the groups)
                 ['touch', 96, 40], ['wait', 40]]                   # the third goal: Artsies


def artsie_goal_line(rom, count):
    """The Goals screen at the Artsies' goal (urbania.sav, the trash sub-goal shown, the goal's count poked),
    opened with taps. Returns the RAM after it (code region + the start of the heap)."""
    fd, script = tempfile.mkstemp(suffix='.json')
    with os.fdopen(fd, 'w') as f:
        json.dump(GOALS_ARTSIES, f)
    try:
        return ram(rom, 5, HEAP_SCAN, pokes=['0x02141AC0=0100010001000100', '0x%08X=%02x' % (ARTSIE_SOLD, count)],
                   script=script, start=['--from', 'urbania'])[HEAP_SCAN]
    finally:
        os.remove(script)


def p_fix_trash_goal():
    """Bug Fixes shows the Artsies' trash count on the Goals screen (hook goals_line_text, the BL text_get of a
    sub-goal line): opened with taps (Goals, Rep Mission, the Artsies), the count at 42, the line is "Clean up the
    city! Recycle 100 piles of trash (42)"; the original ROM has no count. At 100 the number goes."""
    rom = build('fix-trash-goal', [os.path.join(KIT, 'mods', 'bug-fixes')])[0]
    want = b'Clean up the city! Recycle 100 piles of trash (42)\0'
    orig = artsie_goal_line(os.path.join(PROJ, 'base.nds'), 42)
    mod = artsie_goal_line(rom, 42)
    full = artsie_goal_line(rom, 100)
    ok = want not in orig and want in mod and b'trash (100)' not in full
    return ok, 'line with the count 42: original ROM %s, with Bug Fixes %s; at 100 a number shown: %s' % (
        want in orig, want in mod, b'trash (100)' in full)

PHOEBE = 54


def p_npc_life_visit():
    """A living city: in an hour the original game has someone out of town, their routine takes them to a
    place they know (a meal, a club, a park), and the game walks them in there. The visit is read from the
    live timetables in RAM; the clock is set to just before it and that area is loaded."""
    rom = npc_life_rom('npc-life-visit')
    reg = '0x%08X:0x10000' % CODE_BASE
    mem = ram(rom, 1, reg, '0x0214112C:6', start=['--from', 'lobby'])
    st = npcl(mem[reg])
    plans, tables = sim_plans(mem[reg], st['sim']), orig_timetables()
    today = struct.unpack_from('<h', mem['0x0214112C:6'])[0]
    visit = next(((c, h, wd, plans[c][h * 7 + wd]) for wd in range(7) for h in range(8, 23) for c in range(36)
                  if tables[c] and tables[c][h * 7 + wd] == 82 and plans[c][h * 7 + wd] != 82
                  and plans[c][(h - 1) * 7 + wd] != plans[c][h * 7 + wd]), None)
    if not visit:
        return False, 'no daytime visit planned this week'
    c, h, wd, area = visit
    day = today // 7 * 7 + wd                                           # that weekday, same week
    _, core = find_magic(rom, 1, CORE_MAGIC, 8)
    pokes = ['0x0214112C=%s%02x3a' % (struct.pack('<h', day).hex(), h - 1),   # the game clock: that day, hh-1:58
             '0x%08X=00000000' % (core + 36)]                           # core: resync minutes
    snaps, out = snapshots(rom, 'lobby', 4, 450, [HEAP_SCAN, '0x0214112C:6'], pokes=pokes, goto=area)
    shot = sorted(glob.glob(os.path.join(out, '*.png')))
    if shot:
        shutil.copy(shot[-1], os.path.join(OUT, 'npc-life-visit.png'))
    present = [31 + c in people_in(m) for m, _ in snaps]
    hours = [clk[2] for _, clk in snaps]
    ok = present[-1] and hours[-1] == h
    return ok, ('person %d at %02d:00 (day %d): the original game has them out of town; NPC Life sends them to '
                'area %d; there, present: %s (hours %s)') % (31 + c, h, day, area, present, hours)


OBJP_MAGIC = 0x504A424F


def p_npc_use_object():
    """People can use the area's objects with the game's own code (Phase 6 groundwork): in Slice O' Life Pizza
    (51) at 17:05, Phoebe (54) is sent to a chair (activity 56) by `npc_goto_object`: she walks there,
    sits down (state 0x11, sitting animation 0x6B) and stays seated, and when we abort the use (stop byte 3) she stands up
    and goes back to wandering (state 0x23)."""
    rom = build('npc-use-object', ['obj-probe'])[0]
    _, probe = find_magic(rom, 1, OBJP_MAGIC, 4)
    pokes = ['0x0214112E=1105',                                          # 17:05: Phoebe's timetable says 51
             '0x%08X=%s' % (probe + 16, struct.pack('<III', PHOEBE, 400, 56).hex()),   # who, ticks, activity
             '0x%08X=04000000' % (probe + 4)]                            # request 4: the whole sequence
    snaps, out = snapshots(rom, 'lobby', 4, 300, ['0x%08X:0x500' % probe], pokes=pokes, goto=51)
    mem = snaps[-1][0]
    n = struct.unpack_from('<I', mem, 1060)[0]
    log = [struct.unpack_from('<IBBBB', mem, 1064 + 8 * k) for k in range(min(n, 16))]
    steps = {st: (t, state, act, anim) for t, st, state, act, anim in reversed(log) if st}
    shot = sorted(glob.glob(os.path.join(out, '*.png')))
    if len(shot) > 1:
        shutil.copy(shot[1], os.path.join(OUT, 'npc-use-object.png'))
    t2, t4 = steps.get(2, (0,))[0], steps.get(4, (1 << 30,))[0]
    sat = any(st == 0 and state == 0x11 and anim == 0x6B and t2 <= t <= t4 for t, st, state, act, anim in log)
    ok = (struct.unpack_from('<i', mem, 28)[0] == 1 and 2 in steps and sat and 5 in steps
          and steps[5][1] == 0x23)
    fmt = lambda k: ('tick %d state %x action %x anim %x' % steps[k]) if k in steps else 'never'
    return ok, ('sent to a chair: %d; started using it: %s; sitting animation 0x6B: %s; after the abort: '
                '%s; build/proofs/npc-use-object.png') % (struct.unpack_from('<i', mem, 28)[0], fmt(2), sat, fmt(5))


NACT_MAGIC = 0x5443414E
USE_SET = {33, 39, 41, 45, 52, 53, 54, 58}       # the people with the game's object animations (sit 0x6B)


def people_states(mem, base=0x0214DE20):
    """{character id: (state, action, anim)} of the people (entity type 7) in a RAM dump."""
    out = {}
    for k in range(0, len(mem) - 0x148, 4):
        t, i = struct.unpack_from('<HH', mem, k + 8)
        if t == 7 and 31 <= i < 80 and struct.unpack_from('<H', mem, k + 0x146)[0] == i:
            out[i] = (mem[k + 0x104], mem[k + 0x105], mem[k + 0xC7])
    return out


def act_run(name, pokes_at=None, steps=12):
    """NPC Life in the Slice O' Life Pizza (51) at 17:05 (Phoebe, Gramma Hattie and 33 there): people's states and the
    behaviour layer's counters every 150 frames."""
    rom = npc_life_rom(name)
    _, nact = find_magic(rom, 1, NACT_MAGIC, 4)
    snaps, out = snapshots(rom, 'lobby', steps, 150, [HEAP_SCAN, '0x%08X:0x40' % nact],
                           pokes=['0x0214112E=1105'], goto=51, pokes_at=pokes_at)
    res = []
    for mem, c in snaps:
        res.append({'people': people_states(mem), 'sent': struct.unpack_from('<I', c, 4)[0],
                    'aborted': struct.unpack_from('<I', c, 12)[0], 'chats': struct.unpack_from('<I', c, 52)[0]})
    return rom, res, out


def _area_snaps(rom, save, area, steps, every):
    """RAM 0x02100000-0x021FFFFF every `every` frames in an area, from a verify/saves save (DeSmuME)."""
    sys.path.insert(0, os.path.join(KIT, 'verify'))
    import urbz_verify as V
    out = tempfile.mkdtemp(prefix='urbz-proof-')
    script = [['wait', 500], ['press', 'B', 4], ['wait', 300], ['press', 'B', 4], ['wait', 60]] + \
        _area_goto(area) + [['wait', 120]] + sum(([['wait', every], ['shot', 's%02d' % k]] for k in range(steps)), [])
    job = {'rom': os.path.abspath(rom), 'out': out, 'tag': 'snap', 'script': script, 'poke': [],
           'state': V.city_state(os.path.abspath(rom), None, save), 'snap': ['0x02100000:0x100000']}
    res = V.run_child(job, timeout=3000)
    return [open(files[0], 'rb').read() for _, files in res['snaps']], out


def _people_in(mem):
    """{id: (state, action, anim)} of the people in the world entity list of a 0x02100000 RAM dump."""
    rd = lambda a, k: mem[a - 0x02100000:a - 0x02100000 + k]
    out, e = {}, struct.unpack('<I', rd(0x02121AF0, 4))[0]
    while e and 0x02100000 <= e < 0x02200000:
        t, who = struct.unpack('<HH', rd(e + 8, 4))
        if t == 7 and 31 <= who < 80:
            out[who] = (rd(e + 0x104, 1)[0], rd(e + 0x105, 1)[0], rd(e + 0xC7, 1)[0])
        e = struct.unpack('<I', rd(e, 4))[0]
    return out


def p_npc_act():
    """Visible actions (NPC Life, Phase 6): people act out what they're doing with the game's own objects and
    animations. In Slice O' Life Pizza (17:05) people sit on the chairs (state 0x11, anim 0x6B), and nobody
    without the sit animation (with borrowed poses: Lottie) is sent to a chair. In Cafe Z-Bach (cafe.sav,
    socialising) two people chat: they face each other and take turns gesturing (our action 0x30 with gestures
    0x87/0x78/0xDB). (Until the borrowed poses, Gramma Hattie chatted at the pizza place; she now sits.)"""
    rom, res, out = act_run('npc-act')
    sits = sorted({i for r in res for i, (st, ac, an) in r['people'].items() if st == 0x11 and an == 0x6B})
    # (with borrowed poses everyone has the sit set but the people poses.json skips)
    sk = json.load(open(os.path.join(KIT, 'mods', 'npc-life', 'poses.json'))).get('skip', [])
    no_sit = {int(c) for c, gs in sk.items() if 'sit' in gs} if isinstance(sk, dict) else {int(c) for c in sk}
    wrong = sorted({i for r in res for i, (st, ac, an) in r['people'].items() if st in (0x11, 0x26)} & no_sit)
    shots = sorted(glob.glob(os.path.join(out, '*.png')))
    if len(shots) > 4:
        shutil.copy(shots[4], os.path.join(OUT, 'npc-act.png'))
    where = 'cafe'
    for where in ('cafe', 'Urbania Park'):        # (the café has three people: whether two are free at once
        if where == 'cafe':                        #  depends on the timing, so the park at 19:30 is the second try)
            mems, cout = _area_snaps(rom, 'cafe', 42, 40, 150)
        else:
            mems, cout = _npc_snaps(rom, 'urbania', None, 40, 300, clock=(19, 30))
            mems = [m[0] if isinstance(m, (list, tuple)) else m for m in mems]
        states = [_people_in(m) for m in mems]
        talk = [p for p in states if sum(1 for st, ac, an in p.values() if st == 0x23 and ac == 0x30 and an != 0x0A) >= 2]
        gest = sorted({an for p in states for st, ac, an in p.values() if ac == 0x30 and an in (0x87, 0x78, 0xDB)})
        k = mems[-1].find(struct.pack('<I', NACT_MAGIC))
        chats = struct.unpack_from('<I', mems[-1], k + 52)[0] if k >= 0 else 0
        if talk and gest:
            break
    ok = bool(sits) and not wrong and bool(talk) and bool(gest) and chats >= 1
    return ok, ('pizza: sitting (anim 0x6B): %s; sent to objects without the animations: %s; %s: snapshots with '
                'two people chatting: %d, gestures seen: %s, chats started: %d; build/proofs/npc-act.png') % (
        sits, wrong or 'none', where, len(talk), ['%02x' % g for g in gest], chats)


def routine_day(cid, week=0, wd=0):
    """[(minute of the day, area, activity name)] from the routines on the PC (run_test.py day)."""
    out = run([sys.executable, os.path.join(KIT, 'mods', 'npc-life', 'sim', 'run_test.py'), 'day', str(cid),
               str(week), str(wd)])
    rows = []
    for line in out.splitlines()[1:]:
        hm, _, area, act = line.split(None, 3)
        rows.append((int(hm[:2]) * 60 + int(hm[3:]), int(area), act))
    return rows


def p_npc_act_eat():
    """Routines drive object use: Kris's routine has breakfast at home (the Tower Lobby, 66) on Monday of
    week 0 (time from the routines on the PC); at that time NPC Life sends her to the vending machine and
    she eats (state 0x11, animation 0x41: only she has it)."""
    eat = next(((m, a) for m, a, act in routine_day(KRIS) if act == 'eating' and a == 66), None)
    if not eat:
        return False, 'no breakfast at home in Kris\'s routine'
    m = eat[0] - 4                                                      # a few minutes before
    rom = npc_life_rom('npc-act-eat')
    _, core = find_magic(rom, 1, CORE_MAGIC, 8)
    pokes = ['0x0214112E=%02x%02x' % (m // 60, m % 60), '0x%08X=00000000' % (core + 36)]
    snaps, out = snapshots(rom, 'lobby', 16, 150, [HEAP_SCAN], pokes=pokes)
    seen = [people_states(mem).get(KRIS) for mem, in snaps]
    ate = any(s and s[0] == 0x11 and s[2] == 0x41 for s in seen)
    shot = sorted(glob.glob(os.path.join(out, '*.png')))
    if ate:
        k = next(i for i, s in enumerate(seen) if s and s[0] == 0x11 and s[2] == 0x41)
        shutil.copy(shot[k], os.path.join(OUT, 'npc-act-eat.png'))
    return ate, 'breakfast at %02d:%02d in the lobby; Kris (state, action, animation) every 150 frames: %s' % (
        eat[0] // 60, eat[0] % 60, ['%x/%x/%x' % s if s else '-' for s in seen])


def p_npc_act_release():
    """Switching NPC Life off in the game releases everyone acting: nobody stays seated or chatting, and
    they go back to the game's own wandering (state 0x23, actions 7/0x19)."""
    rom = npc_life_rom('npc-act-release')
    off = core_request(rom, 0, 0)
    rom, res, out = act_run('npc-act-release', pokes_at={3: [off]}, steps=6)
    before = res[2]['people']
    acting_before = sorted(i for i, (st, ac, an) in before.items() if st in (0x11, 0x26) or ac == 0x30)
    after = res[-1]['people']
    still = sorted(i for i, (st, ac, an) in after.items() if st in (0x11, 0x26) or ac == 0x30)
    ok = bool(acting_before) and not still and all(st == 0x23 for st, ac, an in after.values())
    return ok, 'acting before the switch: %s; acting 450 frames after it: %s; states after: %s' % (
        acting_before, still or 'nobody', {i: '%x/%x' % (st, ac) for i, (st, ac, an) in after.items()})


def p_npc_body_prototype():
    """Prototype (mod npc-body-proto, off by default): switched on, Kris (45) is drawn with the player's
    female body in her own colours: layered drawing (+0xC5 bit 0x40), the player's body/clothes/hair tables
    in her slots, two palette rows of her own (9-15); switched off again, she gets her own sprite back."""
    rom = build('npc-body-prototype', [os.path.join(TESTS, 'mods', 'npc-body-proto')])[0]
    on, off = core_request(rom, 0, 1), core_request(rom, 0, 0)
    snaps, out = snapshots(rom, 'lobby', 6, 150, [HEAP_SCAN], pokes=['0x0214112E=1205', on], goto=70,
                           pokes_at={4: [off]})
    def kris(mem):
        for k in range(0, len(mem) - 0x148, 4):
            if struct.unpack_from('<HH', mem, k + 8) == (7, KRIS) and struct.unpack_from('<H', mem, k + 0x146)[0] == KRIS:
                e = mem[k:k + 0x148]
                return {'layered': bool(e[0xC5] & 0x40), 'tables': [struct.unpack_from('<I', e, 0xD4 + 12 * j)[0] for j in range(3)],
                        'rows': (e[0xCD], e[0xD9])}
        return None
    states = [kris(m[0]) for m in snaps]
    female = [0x0211E32C, 0x0211DD0C]                      # the player's female body and clothes tables
    during, after = states[3], states[-1]
    ok = (during and during['layered'] and during['tables'][:2] == female and min(during['rows']) >= 9
          and after and not after['layered'] and after['tables'][1:] == [0, 0])
    return ok, 'switched on: %s; switched off: %s (a picture needs melonDS: docs/systems.md)' % (during, after)


def p_npc_anims():
    """New animations for a townsperson (urbz_anims.py): Gramma Hattie (43) has no sit animation; a
    placeholder one (Kris's sit frames in Hattie's colours, made at test time) is built into new assets
    (the game's asset tables are moved to fit them). Sent to a chair, she sits with it: state 0x11,
    animation 0x6B, and the game has loaded the new sheet."""
    work = os.path.join(tempfile.mkdtemp(prefix='urbz-proof-'), 'anim-proof')
    run([sys.executable, os.path.join(KIT, 'kit', 'urbz_anims.py'), 'placeholder', work, '43', 'sit'])
    run([sys.executable, os.path.join(KIT, 'kit', 'urbz_anims.py'), 'build', work])
    run([sys.executable, os.path.join(KIT, 'kit', 'urbz_patch.py'), 'build', '--dir', os.path.join(work, 'code')])
    rom = build('npc-anims', ['obj-probe', work])[0]
    _, probe = find_magic(rom, 1, OBJP_MAGIC, 4)
    pokes = ['0x0214112E=1105',                                          # 17:05: Hattie is in area 51
             '0x%08X=%s' % (probe + 16, struct.pack('<III', 43, 400, 56).hex()),
             '0x%08X=04000000' % (probe + 4)]
    first_new = len(json.load(open(os.path.join(PROJ, 'manifest.json')))['entries']) + 1
    ptrs = struct.unpack('<I', ram(rom, 1, '0x02032CA0:4', start=['--from', 'lobby'])['0x02032CA0:4'])[0]
    table = '0x%08X:%d' % (ptrs + 4 * (first_new - 1), 4 * 7)             # the new assets' load slots
    snaps, out = snapshots(rom, 'lobby', 3, 300, ['0x%08X:0x500' % probe, table], pokes=pokes, goto=51)
    mem, loaded = snaps[1]
    n = struct.unpack_from('<I', mem, 1060)[0]
    log = [struct.unpack_from('<IBBBB', mem, 1064 + 8 * k) for k in range(min(n, 16))]
    sat = any(state == 0x11 and anim == 0x6B for t, st, state, act, anim in log)
    gfx = [first_new + k for k in range(7) if struct.unpack_from('<I', loaded, 4 * k)[0]]
    shot = sorted(glob.glob(os.path.join(out, '*.png')))
    if len(shot) > 1:
        shutil.copy(shot[1], os.path.join(OUT, 'npc-anims.png'))
    ok = ptrs != 0x02130654 and sat and bool(gfx)
    return ok, ('asset tables moved: %s; Hattie on the chair with animation 0x6B: %s; new assets the game loaded: '
                '%s (new ones start at %d); build/proofs/npc-anims.png') % (ptrs != 0x02130654, sat, gfx, first_new)


def p_npc_life_off():
    """Switched off in the game: the timetable pointers go back and people follow their usual timetable."""
    rom = npc_life_rom('npc-life-off')
    res, _ = walkin_run(rom, pokes=[core_request(rom, 0, 0)])
    lits = set(r['literal'] for r in res)
    ok = lits == {0x020E4FD8} and not any(r['present'] for r in res)
    return ok, 'switched off at 17:01: schedule pointer %s (original 020e4fd8); Kris in the lobby: %s' % (
        ', '.join('%08x' % x for x in lits), [r['present'] for r in res])


def p_npc_life_reload():
    """Nothing to save: after saving, power-off and Load-an-Urb, the live timetables are exactly the same
    (each week's plan comes from the game's week number), and the save carries no NPC Life data."""
    import urbz_save
    from urbz_code import name_hash
    rom = npc_life_rom('npc-life-reload')
    reg = '0x%08X:0x10000' % CODE_BASE
    before = ram(rom, 1, reg, start=['--from', 'lobby'])[reg]
    sav = play_export(rom, 'npc-life-reload', ['--from', 'lobby'], SAVEGAME)
    buf = open(sav, 'rb').read()
    blk = dict(urbz_save.mod_block(buf[0x20:0x20 + urbz_save.SLOT_SIZE]) or [])
    after = ram(rom, 30, reg, start=['--sav', sav], script=LOADGAME)[reg]
    a, b = npcl(before), npcl(after)
    same = sim_plans(before, a['sim']) == sim_plans(after, b['sim'])
    ok = same and name_hash('npc-life') not in blk and a['week'] == b['week']
    return ok, 'week %d before, %d after loading; live timetables identical: %s; NPC Life data in the save: %s' % (
        a['week'], b['week'], same, name_hash('npc-life') in blk)


def p_npc_life_page():
    """The NPC Life info page, opened with real touches: Options > Mods > npc-life: info."""
    rom = npc_life_rom('npc-life-page')
    script = os.path.join(tempfile.mkdtemp(prefix='urbz-proof-'), 'page.json')
    json.dump([['wait', 30], ['touch', 128, 180, 8], ['wait', 60], ['touch', 61, 120, 8], ['wait', 60],
               ['shot', 'mods'], ['touch', 192, 28, 8], ['wait', 60], ['shot', 'info']], open(script, 'w'))
    r = ram(rom, 1, '0x02144CEC:4', start=['--from', 'lobby'], script=script)
    ui = struct.unpack('<I', r['0x02144CEC:4'])[0]
    menu = ram(rom, 1, '0x%08X:12' % ui, start=['--from', 'lobby'], script=script)['0x%08X:12' % ui]
    shots = sorted(glob.glob(os.path.join(KIT, 'verify', 'evidence', '*-ram')))[-1]
    for n in ('mods', 'info'):
        shutil.copy(os.path.join(shots, 'ram_%s.png' % n), os.path.join(OUT, 'npc-life-page-%s.png' % n))
    open_menu = struct.unpack_from('<I', menu, 8)[0]
    return open_menu == 6, 'open menu after the taps: %d (6 = a mod\'s info page); screenshots ' \
        'build/proofs/npc-life-page-*.png' % open_menu


def p_melonds():
    """The NPC Life build in melonDS (stricter than DeSmuME): boots, loads the city save, and the
    Mods page matches DeSmuME's. Skipped (FAIL with a message) if melonDS isn't set up."""
    sys.path.insert(0, os.path.join(KIT, 'verify'))
    import urbz_melon as M
    if not M.available():
        return False, 'melonDS not set up: run verify/melonds_setup.sh (Linux), then rerun this proof'
    rom = npc_life_rom('melonds', [os.path.join(TESTS, 'mods', 'clock-speed')])
    taps = [['wait', 120], ['touch', 128, 180, 8], ['wait', 60], ['touch', 61, 120, 8], ['wait', 90],
            ['shot', 'mods']]
    load = [['wait', 600]] + [['press', 'START'], ['wait', 300]] * 4 + [['wait', 300], ['press', 'DOWN', 10],
            ['wait', 60], ['press', 'A', 10], ['wait', 150], ['touch', 220, 117, 15], ['wait', 600],
            ['shot', 'city']]
    boot = dict(M.run(rom, M.BOOT_SCRIPT))
    _, spread = M.screen_stats(boot['boot-20s'])
    shots = dict(M.run(rom, load + taps, sav=os.path.join(KIT, 'verify', 'saves', 'city.sav')))
    script = os.path.join(tempfile.mkdtemp(prefix='urbz-proof-'), 'mods.json')
    json.dump(taps, open(script, 'w'))
    run(VERIFY + ['play', rom, '--city', '--script', script, '--save', os.path.join(OUT, 'melonds-ref.dst')])
    ref = os.path.join(sorted(glob.glob(os.path.join(KIT, 'verify', 'evidence', '*-play')))[-1], 'play_mods.png')
    from PIL import Image
    a = Image.open(shots['mods']).convert('RGB').crop((0, 192, 256, 384))
    b = Image.open(ref).convert('RGB').crop((0, 192, 256, 384))
    same = sum(1 for p, q in zip(a.tobytes()[::3], b.tobytes()[::3]) if abs(p - q) < 24) / (256 * 192)
    for n, f in (('boot', boot['boot-20s']), ('mods', shots['mods'])):
        shutil.copy(f, os.path.join(OUT, 'melonds-%s.png' % n))
    ok = spread > 10 and same > 0.95
    return ok, ('melonDS: top screen after 20 s has detail %.0f (0 = blank); after loading the city save and '
                'tapping Options > Mods, the bottom screen matches DeSmuME %.1f%%; build/proofs/melonds-*.png') % (
        spread, 100 * same)


def p_save_edit():
    """Money and a need edited in a save made later in the game (needs are 8.8 fixed point)."""
    import urbz_save
    src = os.path.join(KIT, 'verify', 'saves', 'lobby.sav')
    dst = os.path.join(OUT, 'edited.sav')
    os.makedirs(OUT, exist_ok=True)
    run([sys.executable, os.path.join(KIT, 'kit', 'urbz_save.py'), 'set', src, dst, '--money', '4321',
         '--motive', 'hunger=12.5'])
    rom, _, _ = build('vanilla', [])

    def load(sav):
        cmd = VERIFY + ['ram', rom, '--sav', sav, '--script',
                        os.path.join(KIT, 'verify', 'scripts', 'loadgame.json'),
                        '--read', '0x02141124:4', '--read', '0x02141204:8']
        out = {l.split(' = ')[0]: bytes.fromhex(l.split(' = ')[1]) for l in run(cmd).splitlines() if ' = ' in l}
        return (struct.unpack('<i', out['0x02141124:4'])[0], s824(out['0x02141204:8'], 0),
                s824(out['0x02141204:8'], 1))
    # Needs keep decaying while the loaded game runs, so compare with the unedited save loaded the same way.
    m0, h0, y0 = load(src)
    money, hunger, hygiene = load(dst)
    saved = struct.unpack_from('<H', open(src, 'rb').read(), 0x20 + urbz_save.F_MOTIVES)[0] / 256
    want = h0 + 12.5 - saved
    ok = money == 4321 and abs(hunger - want) < 0.1 and abs(hygiene - y0) < 0.01
    return ok, 'edited save: money %d (expect 4321); hunger %.2f (expect %.2f = 12.5 minus the same decay); ' \
        'hygiene %.2f (untouched: %.2f)' % (money, hunger, want, hygiene, y0)


def p_lobby_goto():
    """verify/saves/lobby.sav (first goal done, played without pokes) loads in the Tower Lobby
    with Kris at 30; --goto then loads a street through the game's own area loader."""
    rom, _, _ = build('vanilla', [])
    a = ram(rom, 30, '0x02141FEC:4', '0x0214118C:1', '0x02122794:1', '0x02141940:2', start=['--from', 'lobby'])
    b = ram(rom, 30, '0x02141FEC:4', start=['--from', 'lobby', '--goto', '4'])
    area, kris, var = struct.unpack('<I', a['0x02141FEC:4'])[0], a['0x0214118C:1'][0], a['0x02122794:1'][0]
    street = struct.unpack('<I', b['0x02141FEC:4'])[0]
    goal = a['0x02141940:2']
    return (area, kris, var, street) == (66, 30, 1, 4) and goal == b'\x01\x01', \
        'lobby save: area %d (expect 66), Kris %d (expect 30), variant %d (expect 1), first goal active/complete ' \
        '%s (expect 0101); --goto 4: area %d' % (area, kris, var, goal.hex(), street)


def p_text_accents():
    mod = new_mod('accents')
    os.makedirs(os.path.join(mod, 'text'))
    line = 'café, niño, über, ¿qué? ¡Sí!'
    open(os.path.join(mod, 'text', 'strings.tsv'), 'w', encoding='utf-8').write('ID\ttext\n27\t%s\n' % line)
    rom, log, _ = build('accents', [mod])
    import ndspy.rom, urbz_text
    r = ndspy.rom.NintendoDSRom.fromFile(rom)
    rb = r.files[0]
    o = [struct.unpack_from('<I', rb, 4 * i)[0] for i in (54, 55)]
    s = urbz_text.decode_bank(rb[o[0]:o[1]])[27]
    return urbz_text.escape(s) == line, 'string 27 in the built ROM: %s' % urbz_text.escape(s)


def p_grow_neighbour_pair():
    from urbz_sprites import layout_offsets
    mod = new_mod('grow9195')
    os.makedirs(os.path.join(mod, 'unpacked', '09195'))
    size = os.path.getsize(os.path.join(PROJ, 'unpacked', '09195', '000174.bin'))
    random.seed(3)
    open(os.path.join(mod, 'unpacked', '09195', '000174.bin'), 'wb').write(
        bytes(random.randrange(256) for _ in range(size)))
    rom, log, _ = build('grow9195', [mod])
    import ndspy.rom
    rb = ndspy.rom.NintendoDSRom.fromFile(rom).files[0]
    o = [struct.unpack_from('<I', rb, 4 * i)[0] for i in (9195, 9196, 9197)]
    g, l = rb[o[0]:o[1]], rb[o[1]:o[2]]
    offs = [x for _, x in layout_offsets(l)]
    ok = all((struct.unpack_from('<I', g, x)[0] & 0x70) in (0x60, 0x10, 0x00) for x in offs)
    return ok and 're-pointed' in log, 'layout 09196 points at chunk headers after growth: %s' % ok


def p_catalog_price():
    rom, _, _ = build('cheap-shower', ['cheap-shower'])
    v = struct.unpack('<I', ram(rom, 1, '0x020E9B10:4')['0x020E9B10:4'])[0]
    return v == 99, 'object 200 price in RAM: %d (expect 99; shown in the Catalog as $99)' % v


def p_png_sheets_roundtrip():
    """Unchanged PNGs (screen, simple + composite sprites, font sheets, palette) change nothing;
    one edited glyph rebuilds a font; one edited swatch changes the palette."""
    import urbz_png, urbz_font, urbz_palette
    from PIL import Image
    mod = new_mod('sheets')
    for idx in (10747, 1448, 5650):                       # EA logo screen, composite, simple
        out = os.path.join(mod, 'png', '%05d' % idx)
        urbz_png.export_asset(idx, out)
    os.makedirs(os.path.join(mod, 'font'))
    for slot, asset, base in urbz_font.SLOTS:
        nm = urbz_font._name(slot, asset)
        urbz_font.export_font(open(os.path.join(PROJ, 'assets', '%05d.bin' % asset), 'rb').read(),
                              os.path.join(mod, 'font', nm + '.png'), os.path.join(mod, 'font', nm + '.json'))
    os.makedirs(os.path.join(mod, 'palette'))
    urbz_palette.export_palette(open(os.path.join(PROJ, 'assets', '09160.bin'), 'rb').read(),
                                os.path.join(mod, 'palette', '09160.png'))
    _, _, sha = build('sheets-unchanged', [mod])
    m = json.load(open(os.path.join(PROJ, 'manifest.json')))
    same = sha == m['source_sha1']
    p = os.path.join(mod, 'palette', '09160.png')
    im = Image.open(p).convert('RGB'); im.putpixel((24, 8), (255, 0, 255)); im.save(p)
    f = os.path.join(mod, 'font', urbz_font._name(0, 11547) + '.png')
    j = json.load(open(f[:-4] + '.json')); cw, ch = j['cell']
    im = Image.open(f); r, k = divmod(ord('o') - 0x20, 16); im.putpixel((k * cw, r * ch + 1), 1); im.save(f)
    _, log, _ = build('sheets-edited', [mod])
    ok = same and '1 font(s) rebuilt' in log and '1 palette(s) changed' in log
    return ok, 'unchanged sheets identical: %s; edits: %s' % (same, log.strip().split('\n')[-1][-120:])


def p_object_row():
    """Street objects take their OBJ palette row from a per-kind table (record type 16: 0x020C2828[variant])."""
    rom, _, _ = build('vanilla', [])

    def rows(*pokes):
        b = ram(rom, 30, '0x0215E000:0xC000', pokes=pokes, start=['--from', 'lobby', '--goto', '4'])['0x0215E000:0xC000']
        return sorted((struct.unpack_from('<H', b, i + 0xA)[0], (struct.unpack_from('<I', b, i + 0x90)[0] >> 12) & 15)
                      for i in range(0, len(b) - 0x148, 4) if struct.unpack_from('<I', b, i + 0x4C)[0] == 0x0201DC50)
    a = rows()
    b = rows('0x020C2828=' + '08000000' * 5)
    want = [(v, (7, 5, 3, 7, 2)[v]) for v, _ in a]
    ok = bool(a) and a == want and all(r == 8 for _, r in b) and len(a) == len(b)
    return ok, 'Glasstown type-16 objects (variant, row): %s; with the table set to 8: %s' % (a, b)


def critters(mem, base=0x0214DE20):
    """(address, kind) of the critters (entity type 9: chickens and co.) in a RAM dump that starts at base."""
    return [(base + k, struct.unpack_from('<H', mem, k + 10)[0]) for k in range(0, len(mem) - 0x148, 4)
            if struct.unpack_from('<HH', mem, k + 8)[0] == 9 and struct.unpack_from('<H', mem, k + 10)[0] < 16]


def p_pet_place():
    """A pet you carry home: a Chicken (object 225) written into Pockets (item list 23) is placed in the
    starting home (area 68) with real inputs: Pockets, double-tap it, close the menu, walk 3 steps, A.
    It leaves Pockets and becomes a walking chicken (critter kind 1). Without it, no chicken appears."""
    rom = build('vanilla', [])[0]
    s = [["wait", 60], ["touch", 236, 166, 8], ["wait", 90], ["touch", 84, 75, 8], ["wait", 90],
         ["touch", 164, 36, 8], ["wait", 30], ["touch", 164, 36, 8], ["wait", 90], ["touch", 236, 166, 8], ["wait", 60]]
    s += [["press", "DOWN", 12], ["wait", 20]] * 3 + [["press", "A", 6], ["wait", 400]]
    script = os.path.join(tempfile.mkdtemp(prefix='urbz-proof-'), 'place.json')
    json.dump(s, open(script, 'w'))
    reads = ('0x02141338:4', HEAP_SCAN)
    res = {}
    for name, pokes in (('with', ['0x02141338=02', '0x02141892=e1000000']), ('without', [])):
        r = ram(rom, 10, *reads, pokes=pokes, script=script, start=['--city', '--goto', '68'])
        res[name] = (r['0x02141338:4'][0], [k for _, k in critters(r[HEAP_SCAN])])
    ok = res['with'][0] == 1 and 1 in res['with'][1] and 1 not in res['without'][1]
    return ok, 'Pockets count after placing: %d (was 2); critter kinds with: %s, without: %s' % (
        res['with'][0], res['with'][1], res['without'][1])


def place_script(extra=()):
    """Pockets, double-tap the 5th item, close the menu, 3 steps down, A (the starting home, area 68)."""
    s = [["wait", 60], ["touch", 236, 166, 8], ["wait", 90], ["touch", 84, 75, 8], ["wait", 90],
         ["touch", 164, 36, 8], ["wait", 30], ["touch", 164, 36, 8], ["wait", 90], ["touch", 236, 166, 8], ["wait", 60]]
    s += [["press", "DOWN", 12], ["wait", 20]] * 3 + [["press", "A", 6], ["wait", 100]] + list(extra)
    path = os.path.join(tempfile.mkdtemp(prefix='urbz-proof-'), 'place.json')
    json.dump(s, open(path, 'w'))
    return path


def pocket_pokes(obj):
    return ['0x02141338=02', '0x02141892=%s' % struct.pack('<HH', obj, 0).hex()]


def p_objects_new():
    """New objects (urbz_objects.py): tests/mods/obj-new adds 386 "Test Kitten" and 389 "Test Puppy"
    (copies of the Chicken) and 390 "Test Chair" (a copy of the Country Class Chair, 136), with new text.
    The seven object tables move into the code region; the catalog loops and shop count follow. In the
    Recreation catalog the new objects are listed with their names (build/proofs/objects-new.png); the
    chair put in Pockets is placed at home (the place check asks about object 136, through code/objects)
    and drawn: an object entity with id 390 and a sprite (+0x8C), like the original chair's."""
    rom = build('objects-new', ['obj-new'])[0]
    cat = os.path.join(tempfile.mkdtemp(prefix='urbz-proof-'), 'cat.json')
    json.dump([["wait", 60], ["touch", 56, 128, 8], ["wait", 120], ["touch", 130, 128, 8], ["wait", 120],
               ["touch", 196, 51, 8], ["wait", 40], ["touch", 196, 51, 8], ["wait", 40], ["touch", 98, 51, 8],
               ["wait", 60], ["shot", "catalog"]], open(cat, 'w'))
    cmd = VERIFY + ['ram', rom, '--city', '--frames', '1', '--script', cat, '--read', '0x02014130:4',
                    '--read', '0x0203C6AC:4']
    out = run(cmd)
    vals = dict(l.split(' = ') for l in out.splitlines() if ' = ' in l)
    text = struct.unpack('<I', bytes.fromhex(vals['0x02014130:4'].strip()))[0]
    count = struct.unpack('<I', bytes.fromhex(vals['0x0203C6AC:4'].strip()))[0]
    ev = out.strip().splitlines()[-1].split('evidence: ')[-1]
    shot = glob.glob(os.path.join(ev, '*catalog.png'))
    if shot:
        shutil.copy(shot[0], os.path.join(OUT, 'objects-new.png'))
    rows = ram(rom, 1, '0x%08X:0x28' % (text + 0x14 * 386))['0x%08X:0x28' % (text + 0x14 * 386)]
    r386 = struct.unpack_from('<5I', rows, 0)
    r = ram(rom, 10, '0x02141338:4', HEAP_SCAN, pokes=pocket_pokes(390), script=place_script(),
            start=['--city', '--goto', '68'])
    placed, heap = r['0x02141338:4'][0], r[HEAP_SCAN]
    chairs = [struct.unpack_from('<I', heap, k + 0x8C)[0] for k in range(0, len(heap) - 0x148, 4)
              if struct.unpack_from('<HH', heap, k + 8) == (5, 390) and struct.unpack_from('<H', heap, k + 0x146)[0] == 390]
    ok = (text >= CODE_BASE and count == 392 and r386[0] == 0xDD and r386[2] >= 8311 and placed == 1
          and len(chairs) == 1 and chairs[0] != 0)
    return ok, ('object text table at %08x (moved: %s), shop count %d; row 386: model %d, name string %d, page %d; '
                'chair 390 placed at home: Pockets %d (was 2), object entities with id 390: %d, sprite %s; '
                'build/proofs/objects-new.png') % (
        text, text >= CODE_BASE, count, r386[0], r386[2], r386[3], placed, len(chairs),
        ['%08x' % c for c in chairs])


MEM_HI = '0x02100000:0x100000'


def _world_full(mem):
    """[(entity, type, id, x, y, state, action, anim)] of the world entity list in a 0x02100000 RAM dump."""
    rd = lambda a, k: mem[a - 0x02100000:a - 0x02100000 + k]
    e, out = struct.unpack('<I', rd(0x02121AF0, 4))[0], []
    while e and 0x02100000 <= e < 0x02200000:
        t, who = struct.unpack('<HH', rd(e + 8, 4))
        x, y = struct.unpack('<ii', rd(e + 0x18, 8))
        out.append((e, t, who, x >> 16, y >> 16, rd(e + 0x104, 1)[0], rd(e + 0x105, 1)[0], rd(e + 0xC7, 1)[0]))
        e = struct.unpack('<I', rd(e, 4))[0]
    return out


def use_object(rom, obj, at, presses, after, reads=(), pokes=()):
    """Place `obj` at home (place_script), stand the player at `at` = (dx, dy, facing 0-7) from it (the game
    then points at it: research/objects/face_scan.py finds such spots), press `presses` (A opens its menu,
    then the menu's keys), run the `after` steps. Returns ({read: bytes} incl. MEM_HI, evidence folder)."""
    def go(extra, rd):
        out = run(VERIFY + ['ram', rom, '--city', '--goto', '68', '--frames', '1', '--script', place_script(extra)]
                  + sum((['--read', r] for r in rd), []) + sum((['--poke', p] for p in pocket_pokes(obj)), []))
        vals = dict(l.split(' = ', 1) for l in out.splitlines() if ' = ' in l)
        return {r: bytes.fromhex(vals[r].strip()) for r in rd}, out.strip().splitlines()[-1].split('evidence: ')[-1]
    first, _ = go([['wait', 30]], [MEM_HI])
    w = _world_full(first[MEM_HI])
    pl = [e for e in w if e[1] == 0][0]
    ob = [e for e in w if e[1] == 5 and e[2] == obj][0]
    x, y = ob[3] + at[0], ob[4] + at[1]
    steps = [['wait', 30], ['poke', '0x%08X=%s' % (pl[0] + 0x18, struct.pack('<iiii', x << 16, y << 16, x << 16, y << 16).hex())],
             ['poke', '0x%08X=%02x' % (pl[0] + 0x12, at[2])]] + [['poke', p] for p in pokes] + [['wait', 30]]
    for k, b in enumerate(presses):
        steps += [['press', b, 6], ['wait', 60], ['shot', 'menu%d' % k]]
    return go(steps + list(after), [MEM_HI] + list(reads))


CHAIR_AT = (40, 16, 7)                              # where the player points at a chair 136 copy (face_scan)


def p_furniture_quality():
    """Furniture quality (objects.json "quality", 1-5: the class row's byte 0x23, which picks the game's
    multiplier x1.0 ... x2.0 for every need an object fills). Two copies of the Country Class Chair: 440 with
    quality 1 and 441 with quality 5. The player sits on each (A, Sit) with Comfort at 10 and Comfort is
    read 20 s later: the quality-5 chair filled about twice as much."""
    d = new_mod('quality')
    json.dump({'objects': [
        {'id': 440, 'like': 136, 'name': 'Plain Chair', 'price': 50, 'page': 3, 'description': 'q1', 'quality': 1},
        {'id': 441, 'like': 136, 'name': 'Fine Chair', 'price': 500, 'page': 3, 'description': 'q5', 'quality': 5}]},
        open(os.path.join(d, 'objects.json'), 'w'))
    rom = build('furniture-quality', [d])[0]
    got = {}
    for obj in (440, 441):
        r, ev = use_object(rom, obj, CHAIR_AT, ['A', 'A'], [['wait', 60], ['poke', '0x02141214=0000000a'],
                           ['poke', '0x02141C30=0000'],                 # (needs frozen in this early save: thaw)
                           ['wait', 300], ['shot', 'after']], reads=['0x02141204:32'])
        m = struct.unpack('<8i', r['0x02141204:32'])
        me = [e for e in _world_full(r[MEM_HI]) if e[1] == 0][0]
        got[obj] = (m[4] / (1 << 24) - 10, me[5])
    ok = all(st == 0x11 for _, st in got.values()) and got[440][0] > 0.5 and 1.6 <= got[441][0] / got[440][0] <= 2.4
    return ok, 'Comfort gained in 10 s sitting: quality 1 %.1f, quality 5 %.1f (x%.2f; the game: x1.0 vs x2.0)' % (
        got[440][0], got[441][0], got[441][0] / max(got[440][0], 0.01))


def p_furniture_actions():
    """New actions on furniture (objects.json "actions", code/objects): a copy of the Country Class Chair (440)
    offers "Read a Book" (plays like Sit, plus Fun +0.3 a tick, until Fun is full) and "Nap" (like Sit, plus
    Energy +0.1, for 15 game minutes). Its menu lists Sit, Read a Book, Nap, Put in Pocket, Move
    (build/proofs/furniture-actions-menu.png). Read a Book from Fun and Comfort 10: seated, both rise, and
    the player gets up once Fun is full. Nap: still seated 5 s in with Energy rising, up again after the
    15 minutes with Energy short of full."""
    d = new_mod('actions')
    json.dump({'objects': [{'id': 440, 'like': 136, 'name': 'Reading Chair', 'price': 200, 'page': 3,
                            'description': 'actions', 'actions': [
                                {'name': 'Read a Book', 'as': 'Sit', 'fun': 0.3},
                                {'name': 'Nap', 'as': 'Sit', 'energy': 0.1, 'minutes': 15}]}]},
              open(os.path.join(d, 'objects.json'), 'w'))
    rom = build('furniture-actions', [d])[0]
    low = [['poke', '0x02141C30=0000'], ['poke', '0x02141214=0000000a'], ['poke', '0x0214121C=0000000a'],
           ['poke', '0x0214120C=0000000a']]                     # thaw needs; Comfort, Fun, Energy 10

    def go(keys, waits):
        out = []
        for w in waits:
            r, ev = use_object(rom, 440, CHAIR_AT, keys, low + [['wait', w], ['shot', 'after']], reads=['0x02141204:32'])
            m = [v / (1 << 24) for v in struct.unpack('<8i', r['0x02141204:32'])]
            me = [e for e in _world_full(r[MEM_HI]) if e[1] == 0][0]
            out.append((me[5], m, ev))
        return out
    read = go(['A', 'DOWN', 'A'], (240, 1200))
    nap = go(['A', 'DOWN', 'DOWN', 'A'], (300, 1200))
    menu = glob.glob(os.path.join(read[0][2], '*menu1.png'))
    if menu:
        shutil.copy(menu[0], os.path.join(OUT, 'furniture-actions-menu.png'))
    ok = (read[0][0] == 0x11 and read[0][1][6] > 20 and read[0][1][4] > 15 and read[1][0] == 0x10 and read[1][1][6] >= 99
          and nap[0][0] == 0x11 and nap[0][1][2] > 15 and nap[1][0] == 0x10 and nap[1][1][2] < 99)
    f = lambda r: 'state %02x, Fun %.0f, Comfort %.0f, Energy %.0f' % (r[0], r[1][6], r[1][4], r[1][2])
    return ok, ('Read a Book: 4 s in %s; 20 s in %s. Nap: 5 s in %s; 20 s in %s; '
                'build/proofs/furniture-actions-menu.png') % (f(read[0]), f(read[1]), f(nap[0]), f(nap[1]))


def p_furniture_melonds():
    """mods/more-furniture in melonDS with real buttons: the Club Armchair (430, rendered from your Sims 3) placed
    at home and the player beside it (a save made in DeSmuME). Loaded in melonDS: A opens its menu (Sit, Read a
    Book, ...), DOWN + A reads: the player sits, and is up again later (build/proofs/furniture-melonds-*.png).
    The same save in DeSmuME: Fun rises while reading."""
    if not _sources('sims3'):
        return None, 'skipped: no sims3 in sources.json'
    sys.path.insert(0, os.path.join(KIT, 'verify'))
    import urbz_melon as M
    if not M.available():
        return False, 'melonDS not set up: run verify/melonds_setup.sh (Linux), then rerun this proof'
    rom = build('furniture', [os.path.join(KIT, 'mods', 'more-furniture')])[0]
    work = tempfile.mkdtemp(prefix='urbz-proof-')
    r, _ = use_object(rom, 430, CHAIR_AT, [], [])
    w = _world_full(r[MEM_HI])
    pl = [e for e in w if e[1] == 0][0]
    ob = [e for e in w if e[1] == 5 and e[2] == 430][0]
    x, y = ob[3] + CHAIR_AT[0], ob[4] + CHAIR_AT[1]
    steps = [['wait', 30], ['poke', '0x%08X=%s' % (pl[0] + 0x18, struct.pack('<iiii', x << 16, y << 16, x << 16, y << 16).hex())],
             ['poke', '0x%08X=%02x' % (pl[0] + 0x12, CHAIR_AT[2])], ['wait', 30]]
    sp = os.path.join(work, 'mk.json')
    json.dump(json.load(open(place_script(steps))) + json.load(open(os.path.join(KIT, 'verify', 'scripts', 'savegame.json'))),
              open(sp, 'w'))
    sav = os.path.join(work, 'chair.sav')
    run(VERIFY + ['play', rom, '--city', '--goto', '68', '--script', sp, '--save', os.path.join(work, 'x.dst'),
                  '--export-sav', sav] + sum((['--poke', p] for p in pocket_pokes(430)), []))
    read = [['press', 'A', 6], ['wait', 60], ['shot', 'menu'], ['press', 'DOWN', 6], ['wait', 30], ['press', 'A', 6],
            ['wait', 240], ['shot', 'reading'], ['wait', 900], ['shot', 'later']]
    try:
        shots = dict(M.run(rom, MELON_LOAD + [['wait', 60]] + read, sav=sav, out=os.path.join(work, 'melon')))
    except RuntimeError:                             # (melonDS now and then fails to start: once more)
        shots = dict(M.run(rom, MELON_LOAD + [['wait', 60]] + read, sav=sav, out=os.path.join(work, 'melon')))
    for n in ('menu', 'reading', 'later'):
        shutil.copy(shots[n], os.path.join(OUT, 'furniture-melonds-%s.png' % n))
    # the same in DeSmuME, with numbers: the player's state and Fun
    lp = os.path.join(work, 'l.json')
    json.dump(_load() + [['poke', '0x02141C30=0000'], ['poke', '0x0214121C=0000000a']] + read[:6] + [['wait', 240]],
              open(lp, 'w'))
    out = run(VERIFY + ['ram', rom, '--sav', sav, '--script', lp, '--frames', '1', '--read', MEM_HI])
    mem = bytes.fromhex(dict(l.split(' = ', 1) for l in out.splitlines() if ' = ' in l)[MEM_HI].strip())
    me = [e for e in _world_full(mem) if e[1] == 0][0]
    fun = struct.unpack_from('<i', mem, 0x0214121C - 0x02100000)[0] / (1 << 24)
    from PIL import Image
    seated = Image.open(shots['reading']).convert('RGB').crop((0, 0, 256, 192)).tobytes() != \
        Image.open(shots['later']).convert('RGB').crop((0, 0, 256, 192)).tobytes()
    ok = me[5] == 0x11 and fun > 20 and seated
    return ok, ('melonDS: menu, reading and later screens (they differ: %s); DeSmuME from the same save, 4 s into '
                'Read a Book: state %02x, Fun %.0f (from 10); build/proofs/furniture-melonds-*.png') % (seated, me[5], fun)


def p_pets_data():
    """Pets as data (mods/pets: pets.json; urbz_pets.py + code/pets-kit): the Puppy (object 386, from the
    rooster) and the Kitten (389, from the chicken) get critter kinds 7 and 8. Each, placed at home, becomes
    a critter of its own kind; put in the game's pick-up state (state 0x12, action 0x0E), it goes back to
    Pockets as its own object."""
    rom = build('pets', [os.path.join(KIT, 'mods', 'pets')])[0]
    start, res, ok = ['--city', '--goto', '68'], [], True
    for obj, kind in ((386, 7), (389, 8)):
        r = ram(rom, 10, HEAP_SCAN, pokes=pocket_pokes(obj), script=place_script(), start=start)[HEAP_SCAN]
        mine = [a for a, k in critters(r) if k == kind]
        if not mine:
            res.append('%d: no kind-%d critter (kinds %s)' % (obj, kind, [k for _, k in critters(r)]))
            ok = False
            continue
        a = mine[0]
        script = place_script([["poke", "0x%08X=0000" % (a + 0x108)], ["poke", "0x%08X=120E" % (a + 0x104)],
                               ["wait", 60]])
        r2 = ram(rom, 10, HEAP_SCAN, '0x02141338:4', '0x0214188C:12', pokes=pocket_pokes(obj), script=script,
                 start=start)
        slot = struct.unpack_from('<H', r2['0x0214188C:12'], 6)[0]
        i = r2[HEAP_SCAN].find(struct.pack('<I', 0x43544550))
        spawned, picked, n = struct.unpack_from('<III', r2[HEAP_SCAN], i + 4)
        left = [k for _, k in critters(r2[HEAP_SCAN])]
        good = r2['0x02141338:4'][0] == 2 and slot == obj and kind not in left and (spawned, picked) == (1, 1) and n >= 2
        ok = ok and good
        res.append('%d -> kind %d -> picked up: Pockets slot 2 = %d, kinds left %s, counters %s' % (
            obj, kind, slot, left, (spawned, picked, n)))
    return ok, '; '.join(res)


def p_mods_split():
    """Pets and new furniture are separate mods (mods/pets: pets.json, 386 and 389-429; mods/more-furniture: 430-511):
    each builds alone and both build together. With more-furniture alone, its armchair (430, a copy of
    the Country Class Chair) put in Pockets is placed at home and drawn; the Furniture catalog page at
    its end: build/proofs/mods-split.png."""
    pets, furn = os.path.join(KIT, 'mods', 'pets'), os.path.join(KIT, 'mods', 'more-furniture')
    reports = {}
    for name, mods in (('split-pets', [pets]), ('split-furniture', [furn]), ('split-both', [pets, furn])):
        log = build(name, mods)[1]
        reports[name] = [l for l in log.splitlines() if l.startswith('objects:')]
    pet_objs = [p['object'] for p in json.load(open(os.path.join(pets, 'pets.json')))['pets']]
    if os.path.exists(os.path.join(pets, 'objects.json')):          # its other objects (Pet Treats)
        pet_objs += [o['id'] for o in json.load(open(os.path.join(pets, 'objects.json')))['objects']]
    pet_objs = sorted(pet_objs)
    furn_objs = sorted(o['id'] for o in json.load(open(os.path.join(furn, 'objects.json')))['objects'])
    tup = lambda xs: '(%s)' % ', '.join(map(str, xs))
    want = {'split-pets': tup(pet_objs), 'split-furniture': tup(furn_objs), 'split-both': tup(sorted(pet_objs + furn_objs))}
    builds_ok = all(r and want[n] in r[0] for n, r in reports.items())
    rom = os.path.join(OUT, 'split-furniture.nds')
    cat = os.path.join(tempfile.mkdtemp(prefix='urbz-proof-'), 'cat.json')
    json.dump([["wait", 60], ["touch", 56, 128, 8], ["wait", 120], ["touch", 56, 128, 8], ["wait", 120]] +
              [["touch", 196, 51, 8], ["wait", 30]] * 9 + [["touch", 98, 51, 8], ["wait", 60], ["shot", "furniture"]], open(cat, 'w'))
    out = run(VERIFY + ['ram', rom, '--city', '--frames', '1', '--script', cat, '--read', '0x02141124:4'])
    ev = out.strip().splitlines()[-1].split('evidence: ')[-1]
    shot = glob.glob(os.path.join(ev, '*furniture.png'))
    if shot:
        shutil.copy(shot[0], os.path.join(OUT, 'mods-split.png'))
    r = ram(rom, 10, '0x02141338:4', HEAP_SCAN, pokes=pocket_pokes(430), script=place_script(),
            start=['--city', '--goto', '68'])
    placed, heap = r['0x02141338:4'][0], r[HEAP_SCAN]
    chairs = [struct.unpack_from('<I', heap, k + 0x8C)[0] for k in range(0, len(heap) - 0x148, 4)
              if struct.unpack_from('<HH', heap, k + 8) == (5, 430) and struct.unpack_from('<H', heap, k + 0x146)[0] == 430]
    ok = builds_ok and placed == 1 and len(chairs) == 1 and chairs[0] != 0
    return ok, ('builds: %s; more-furniture alone: armchair 430 placed (Pockets %d, was 2), entities %d, sprite %s; '
                'build/proofs/mods-split.png') % (
        '; '.join('%s %s' % (n, r[0][9:40] if r else 'FAILED') for n, r in reports.items()), placed, len(chairs),
        ['%08x' % c for c in chairs])


def p_pets_art(extra=(), name='pets-art'):
    """Pets with their own art (urbz_art.py + urbz_pets.py): a copy of mods/pets where the Kitten has
    placeholder art made at test time (the chicken's frames in orange, with a new palette), built together
    with an urbz_anims mod (Gramma Hattie's placeholder sit) so two mods add art at once. The Kitten's
    critter row points at new art files (numbers after the game's and the anims mod's) and its palette is
    a new file; placed at home it runs around as kind 8 (build/proofs/pets-art.png)."""
    work = tempfile.mkdtemp(prefix='urbz-proof-')
    pets, anims = os.path.join(work, 'pets'), os.path.join(work, 'anim-proof')
    shutil.copytree(os.path.join(KIT, 'mods', 'pets'), pets)
    run([sys.executable, os.path.join(KIT, 'kit', 'urbz_art.py'), 'placeholder', pets, 'kitten'])
    run([sys.executable, os.path.join(KIT, 'kit', 'urbz_anims.py'), 'placeholder', anims, '43', 'sit'])
    run([sys.executable, os.path.join(KIT, 'kit', 'urbz_anims.py'), 'build', anims])
    run([sys.executable, os.path.join(KIT, 'kit', 'urbz_patch.py'), 'build', '--dir', os.path.join(anims, 'code')])
    n_game0 = len(json.load(open(os.path.join(PROJ, 'manifest.json')))['entries'])
    n_anims0 = len([f for f in os.listdir(os.path.join(anims, 'assets')) if f.endswith('.bin')])
    extra = extra(n_game0 + n_anims0) if callable(extra) else list(extra)
    rom, log, _ = build(name, [anims] + extra + [pets])
    line = [l for l in log.splitlines() if l.startswith('pets:')]
    n_game = len(json.load(open(os.path.join(PROJ, 'manifest.json')))['entries'])
    n_anims = len([f for f in os.listdir(os.path.join(anims, 'assets')) if f.endswith('.bin')])
    lits = ram(rom, 1, '0x02029858:4', '0x0202A824:4', start=['--from', 'lobby'])
    anims_at = struct.unpack('<I', lits['0x02029858:4'])[0]
    pals_at = struct.unpack('<I', lits['0x0202A824:4'])[0]
    rows = ram(rom, 1, '0x%08X:0x28' % (anims_at + 0x28 * 8), '0x%08X:4' % (pals_at + 4 * 8),
               start=['--from', 'lobby'])
    rec = struct.unpack_from('<I', rows['0x%08X:0x28' % (anims_at + 0x28 * 8)], 0)[0]
    pal = struct.unpack('<I', rows['0x%08X:4' % (pals_at + 4 * 8)])[0]
    gfx = struct.unpack('<I', ram(rom, 1, '0x%08X:4' % rec, start=['--from', 'lobby'])['0x%08X:4' % rec])[0]
    shot = os.path.join(work, 'shot.json')
    s = json.load(open(place_script()))
    json.dump(s + [["wait", 80], ["shot", "kitten"]], open(shot, 'w'))
    out = run(VERIFY + ['ram', rom, '--city', '--goto', '68', '--frames', '5', '--script', shot,
                        '--read', HEAP_SCAN] + sum([['--poke', p] for p in pocket_pokes(389)], []))
    heap = bytes.fromhex([l for l in out.splitlines() if ' = ' in l][0].split(' = ')[1].strip())
    kinds = [k for _, k in critters(heap)]
    ev = out.strip().splitlines()[-1].split('evidence: ')[-1]
    pic = glob.glob(os.path.join(ev, '*kitten.png'))
    if pic:
        shutil.copy(pic[0], os.path.join(OUT, name + '.png'))
    first_pet = n_game + n_anims + 1 + len(extra)       # game id of the pets' first new file
    ok = (bool(line) and 'Kitten (kind 8, from chicken, own art)' in line[0] and anims_at >= CODE_BASE
          and gfx >= first_pet and pal >= first_pet and 8 in kinds)
    return ok, ('%s; anims mod files %d; Kitten slot 0 records at %08x, first gfx id %d, palette id %d '
                '(new from %d); placed: critter kinds %s; build/proofs/%s.png') % (
        line[0] if line else 'no pets line', n_anims, rec, gfx, pal, first_pet, kinds, name)


def p_rom_grow():
    """The ROM can grow past the original 32 MB: a test mod adds 40 MB of padding as the first new asset, so
    the pets' and animations' new art files land beyond 64 MB of the ROM. The builder writes a bigger chip
    size into the header; DeSmuME places and draws the Kitten from those files (as in pets-art) and melonDS
    boots the same ROM."""
    def pad(number):                                # numbered after the anims mod's own new files
        d = new_mod('grow-pad')
        os.makedirs(os.path.join(d, 'assets'))
        random.seed(11)
        open(os.path.join(d, 'assets', '%05d.bin' % number), 'wb').write(
            bytes(random.getrandbits(8) for _ in range(1 << 16)) * 640)      # 40 MB
        return [d]
    ok, detail = p_pets_art(extra=pad, name='rom-grow')
    rom = os.path.join(OUT, 'rom-grow.nds')
    h = open(rom, 'rb').read(0x200)
    used = struct.unpack_from('<I', h, 0x80)[0]
    size_ok = used > 64 << 20 and (128 << 10) << h[0x14] >= os.path.getsize(rom) >= used
    melon = ''
    import urbz_melon
    if urbz_melon.available():
        for attempt in range(2):                    # (melonDS now and then fails to start under xvfb: once more)
            r = subprocess.run([sys.executable, os.path.join(KIT, 'verify', 'urbz_melon.py'), 'boot', rom],
                               capture_output=True, text=True)
            melon = r.stdout or 'failed: ' + ' '.join(r.stderr.split())[-200:]
            if 'boot: OK' in melon:
                break
    melon_ok = 'boot: OK' in melon or not urbz_melon.available()
    return ok and size_ok and melon_ok, 'ROM %.1f MB used, header chip size %d MB; melonDS: %s; %s' % (
        used / 2 ** 20, (128 << h[0x14]) >> 10, (melon.strip().splitlines() or ['not installed'])[-1][:60], detail)


# ---------------------------------------------------------------- imports from other Sims DS games

def _sources(*games):
    """The local sources.json entries (urbz_import.py), or None when a game isn't set up here."""
    p = os.path.join(KIT, 'sources.json')
    src = json.load(open(p)) if os.path.exists(p) else {}
    return src if all(g in src and os.path.exists(src[g]) for g in games) else None


def p_import_render():
    """urbz_import.py reads Apartment Pets' 3D dog (GX display list, skeleton, walk animation, textures)
    and renders it at the Urbz camera: the beagle textures resolve by hash, the walk moves its legs (frames
    differ), and the picture has the expected size (~0.41 m tall: ~15 px at 42 px per metre)."""
    if not _sources('aptpets'):
        return None, 'skipped: no aptpets in sources.json (your own copy of The Sims 2: Apartment Pets)'
    import numpy as np
    import urbz_import as I
    g, info = I.find_model('aptpets', 'dog')
    m = I.Model(g, info, {'collie2': 'beagle', 'collie': 'beagle'})
    names = sorted({n.split('/')[-1] for n in m.texture_names})
    a = I.render_model(m, 90, 'walk', 0)
    b = I.render_model(m, 90, 'walk', m.frames('walk') // 2)
    ys = np.nonzero(a[..., 3])[0]
    h = ys.max() - ys.min() + 1 if len(ys) else 0
    moved = int((a[..., 3] != b[..., 3]).sum())
    ok = 'body_beagle.nitro_texture' in names and 12 <= h <= 20 and moved > 20
    return ok, 'textures %s; side view %d px tall; walk frame 0 vs middle: %d pixels differ' % (
        ', '.join(n.replace('.nitro_texture', '') for n in names), h, moved)


def _import_mod():
    d = new_mod('imports')
    json.dump({'objects': [
        {'id': 440, 'like': 136, 'name': 'Green Lounger', 'price': 140, 'page': 3, 'description': 'Imported.',
         'import': {'from': 'aptpets', 'model': 'armchair4'}},
        {'id': 441, 'like': 136, 'name': 'Dog Basket', 'price': 40, 'page': 4, 'description': 'Imported.',
         'import': {'from': 'aptpets', 'model': 'dog_basket'}}]}, open(os.path.join(d, 'objects.json'), 'w'))
    json.dump({'pets': [
        {'name': 'Puppy', 'object': 386, 'from': 'rooster', 'price': 60, 'description': 'A beagle pup.',
         'import': {'from': 'aptpets', 'model': 'dog', 'textures': {'collie2': 'beagle', 'collie': 'beagle'}}},
        {'name': 'Kitten', 'object': 389, 'from': 'chicken', 'price': 45, 'description': 'A kitten.',
         'import': {'from': 'aptpets', 'model': 'cat'}}]}, open(os.path.join(d, 'pets.json'), 'w'))
    return build('imports', [d])


def p_import_furniture():
    """Furniture from Apartment Pets (objects.json "import"): an armchair (440) and a dog basket (441) are
    rendered into new art with their own palettes and icons. In Pockets both show their new icons (model
    numbers 633+, the icon table moved); placed at home, the armchair is an object entity drawn in a palette
    of its own (entity flag 0x20 and its palette table in the code region, through code/objects)
    (build/proofs/import-pockets.png, import-furniture.png)."""
    if not _sources('aptpets'):
        return None, 'skipped: no aptpets in sources.json'
    rom, log, _ = _import_mod()
    line = [l for l in log.splitlines() if l.startswith('objects:')]
    lit = struct.unpack('<I', ram(rom, 1, '0x0204E7B0:4')['0x0204E7B0:4'])[0]
    text = struct.unpack('<I', ram(rom, 1, '0x02014130:4')['0x02014130:4'])[0]
    model = struct.unpack('<I', ram(rom, 1, '0x%08X:4' % (text + 0x14 * 440))['0x%08X:4' % (text + 0x14 * 440)])[0]
    pk = os.path.join(tempfile.mkdtemp(prefix='urbz-proof-'), 'pk.json')
    json.dump([["wait", 60], ["touch", 236, 166, 8], ["wait", 90], ["touch", 84, 75, 8], ["wait", 90],
               ["shot", "pockets"]], open(pk, 'w'))
    out = run(VERIFY + ['ram', rom, '--city', '--frames', '1', '--script', pk, '--poke', '0x02141338=03',
                        '--poke', '0x02141892=' + struct.pack('<HHHH', 440, 0, 441, 0).hex()])
    ev = out.strip().splitlines()[-1].split('evidence: ')[-1]
    for f in glob.glob(os.path.join(ev, '*pockets.png')):
        shutil.copy(f, os.path.join(OUT, 'import-pockets.png'))
    sc = place_script([["wait", 30], ["shot", "placed"]])
    out = run(VERIFY + ['ram', rom, '--city', '--goto', '68', '--frames', '1', '--script', sc, '--read', HEAP_SCAN,
                        '--read', '0x02141338:4'] + sum([['--poke', p] for p in pocket_pokes(440)], []))
    vals = dict(l.split(' = ') for l in out.splitlines() if ' = ' in l)
    heap = bytes.fromhex(vals[HEAP_SCAN].strip())
    ev = out.strip().splitlines()[-1].split('evidence: ')[-1]
    for f in glob.glob(os.path.join(ev, '*placed.png')):
        shutil.copy(f, os.path.join(OUT, 'import-furniture.png'))
    ents = [(struct.unpack_from('<I', heap, k + 0xC)[0], struct.unpack_from('<I', heap, k + 0xC8)[0])
            for k in range(0, len(heap) - 0x148, 4)
            if struct.unpack_from('<HH', heap, k + 8) == (5, 440) and struct.unpack_from('<H', heap, k + 0x146)[0] == 440]
    own = [e for e in ents if e[0] & 0x20 and CODE_BASE <= e[1] < CODE_BASE + 0x70000]
    ok = bool(line) and 'own art: 440, 441' in line[0] and lit >= CODE_BASE and model >= 633 and len(own) == 1
    return ok, ('%s; icon table at %08x, object 440 model %d; placed: entities with id 440 %s, own palette %s; '
                'build/proofs/import-pockets.png, import-furniture.png') % (
        line[0] if line else 'no objects line', lit, model, len(ents), bool(own))


def p_import_pet():
    """Pets from Apartment Pets (pets.json "import"): the Puppy is the 3D beagle and the Kitten the cat,
    rendered in every direction and frame the rooster and chicken have, with their walk animations and a
    drop shadow. Placed at home they run around as critter kinds 7 and 8 (build/proofs/import-pet.png)."""
    if not _sources('aptpets'):
        return None, 'skipped: no aptpets in sources.json'
    rom, log, _ = _import_mod()
    line = [l for l in log.splitlines() if l.startswith('pets:')]
    sc = place_script([["wait", 30], ["shot", "pet"]])
    out = run(VERIFY + ['ram', rom, '--city', '--goto', '68', '--frames', '5', '--script', sc, '--read', HEAP_SCAN]
              + sum([['--poke', p] for p in pocket_pokes(386)], []))
    heap = bytes.fromhex([l for l in out.splitlines() if ' = ' in l][0].split(' = ')[1].strip())
    kinds = [k for _, k in critters(heap)]
    ev = out.strip().splitlines()[-1].split('evidence: ')[-1]
    for f in glob.glob(os.path.join(ev, '*pet.png')):
        shutil.copy(f, os.path.join(OUT, 'import-pet.png'))
    ok = bool(line) and 'Puppy (kind 7, from rooster, own art)' in line[0] and 'Kitten (kind 8, from chicken, own art)' \
        in line[0] and 7 in kinds
    return ok, '%s; placed Puppy: critter kinds %s; build/proofs/import-pet.png' % (line[0] if line else 'no pets line', kinds)


def p_pet_walk():
    """Every pet in mods/pets walks instead of sliding: the game switches a critter to its walk animation
    (slot 1) when it starts moving and back to stand (slot 0) when it stops, but only for kind 1 (the
    Chicken); code/pets-kit lets every pet pass that test. Each pet placed at home on its own: calls of
    critter_play_anim from those two places in critter_behaviour, over 900 frames. (With sources.json the
    pets are the Apartment Pets animals; their frames must fit the critter's 32 tiles, or they turn to
    garbage: checked here too.)"""
    rom = build('pet-walk', [os.path.join(KIT, 'mods', 'pets')])[0]
    pets = json.load(open(os.path.join(KIT, 'mods', 'pets', 'pets.json')))['pets']
    sc = place_script()
    res, ok = [], True
    for pet in pets:
        out = run(VERIFY + ['watch', rom, '--city', '--goto', '68', '--script', sc, '--frames', '900',
                            '--hook', 'exec:0x02029804'] + sum([['--poke', p] for p in pocket_pokes(pet['object'])], []))
        hits = [h for h in (l.split() for l in out.splitlines()) if len(h) >= 7 and h[0].isdigit() and h[1] == 'exec']
        walk = sum(1 for h in hits if h[4].lower() == '0202a754' and h[6] == '1')
        stand = sum(1 for h in hits if h[4].lower() == '0202a778' and h[6] == '0')
        ok = ok and walk > 0 and stand > 0
        res.append('%s %d/%d' % (pet['name'], walk, stand))
    import numpy as np
    from PIL import Image
    sys.path.insert(0, KIT); sys.path.insert(0, os.path.join(KIT, 'kit'))
    import urbz_import as I
    big = []
    for d in glob.glob(os.path.join(KIT, 'build', 'imports', 'pets-*')):
        w = max([I._tiles(np.array(Image.open(f).convert('RGBA'))) for f in glob.glob(os.path.join(d, '*', 'dir*', '*.png'))] or [0])
        if w > I.PET_MAX_TILES:
            big.append('%s %d tiles' % (os.path.basename(d), w))
    return ok and not big, 'walk/stand switches per pet: %s; art within %d tiles: %s' % (
        ', '.join(res), I.PET_MAX_TILES, ('NO: ' + ', '.join(big)) if big else 'yes')


def _area_goto(area, entry=0):
    """Script steps: load an area through the game's own loader (the harness --goto, mid-script)."""
    return [['poke', '0x027C009C=81000000'], ['poke', '0x027C00A0=00000000'],
            ['poke', '0x027C00A4=%s' % struct.pack('<I', area).hex()], ['poke', '0x02141C28=%02x' % entry],
            ['wait', 500]]


def _pocket_place(obj, steps):
    """Script steps (in the apartment save): put obj in Pockets, take it out, walk `steps`, A."""
    return [['poke', '0x0214188C=' + struct.pack('<HI', obj, 0).hex()], ['poke', '0x02141338=01'], ['wait', 20],
            ["touch", 236, 166, 8], ["wait", 90], ["touch", 84, 75, 8], ["wait", 90],
            ["touch", 131, 36, 8], ["wait", 30], ["touch", 131, 36, 8], ["wait", 90], ["touch", 236, 166, 8],
            ["wait", 60]] + sum(([["press", k, 12], ["wait", 20]] for k in steps), []) + [["press", "A", 6], ["wait", 200]]


PETS_STATS = ('kept', 'respawned', 'forgot', 'loads', 'loaded', 'acts', 'talks', 'last_pick', 'actions_done',
              'a_presses', 'a_state', 'a_dx', 'a_dy', 'a_faces', 'mood0', 'n', 'act_mask', 'greets', 'px', 'py',
              'to_bed', 'in_bed', 'bed0', 'moved', 'quest', 'trust', 'adopter', 'stray_n', 'pet0', 'msgs', 'stray_fed', 'adopt_walk', 'page_lines',
              'person_skips', 'brought')


def _pets_stats(heap):
    """code/pets-kit's counters ('PETS') as a dict; mood0 = hunger | happy << 8 | mode << 16 | action << 24."""
    k = heap.find(struct.pack('<I', 0x53544550))
    if k < 0:
        return None
    return dict(zip(PETS_STATS, struct.unpack_from('<%dI' % len(PETS_STATS), heap, k + 4)))


def p_pets_persist():
    """Pets stay (Phase 9): the game forgets critters when you leave an area and doesn't save them, so a pet
    let loose at home was lost. code/pets-kit keeps "my pets" (object, kind, place, needs) in the mod save
    data and puts them back when you come home or load. From the apartment save: place the Puppy and the
    Kitten; go out to Urbania Park and back (both there); save, power off, load (both there)."""
    rom = build('pets-persist', [os.path.join(KIT, 'mods', 'pets')])[0]
    sav0 = os.path.join(KIT, 'verify', 'saves', 'apartment.sav')
    load = json.load(open(os.path.join(KIT, 'verify', 'scripts', 'loadgame.json'))) + [['press', 'B', 6], ['wait', 60]]
    place = _pocket_place(386, ['DOWN'] * 3) + _pocket_place(389, ['RIGHT'] * 2)
    work = tempfile.mkdtemp(prefix='urbz-proof-')

    def kinds_after(script, sav):
        p = os.path.join(work, 's.json')
        json.dump(script, open(p, 'w'))
        out = run(VERIFY + ['ram', rom, '--sav', sav, '--script', p, '--frames', '60', '--read', HEAP_SCAN])
        heap = bytes.fromhex([l for l in out.splitlines() if ' = ' in l][0].split(' = ')[1].strip())
        return sorted(k for _, k in critters(heap) if k >= 7), _pets_stats(heap)
    placed, _ = kinds_after(load + place, sav0)
    back, _ = kinds_after(load + place + _area_goto(19) + _area_goto(22), sav0)
    sav = os.path.join(work, 'pets.sav')
    s = os.path.join(work, 'save.json')
    json.dump(load + place + json.load(open(os.path.join(KIT, 'verify', 'scripts', 'savegame.json'))), open(s, 'w'))
    run(VERIFY + ['play', rom, '--sav', sav0, '--script', s, '--save', os.path.join(work, 'x.dst'), '--export-sav', sav])
    loaded, stats = kinds_after(load + [['wait', 240]], sav)
    ok = placed == [7, 8] and back == [7, 8] and loaded == [7, 8]
    return ok, 'pet critters: placed %s, after a trip out %s, after save + power-off + load %s (pets-kit: loaded %s, ' \
        'respawned %s)' % (placed, back, loaded, stats['loaded'] if stats else '?', stats['respawned'] if stats else '?')


def p_pets_icons():
    """Each pet has its own icon (Phase 9): the builder renders it with the pet's art and gives the pet object
    a new model number (633+) in the moved icon table. Pockets with all the pets: build/proofs/pets-icons.png."""
    rom = build('pets-icons', [os.path.join(KIT, 'mods', 'pets')])[0]
    pets = json.load(open(os.path.join(KIT, 'mods', 'pets', 'pets.json')))['pets']
    text = struct.unpack('<I', ram(rom, 1, '0x02014130:4')['0x02014130:4'])[0]
    reads = ['0x%08X:4' % (text + 0x14 * p['object']) for p in pets]
    r = ram(rom, 1, *reads)
    models = [struct.unpack('<I', r[k])[0] for k in reads]
    slots = b''.join(struct.pack('<HI', p['object'], 0) for p in pets[:8])
    sc = os.path.join(tempfile.mkdtemp(prefix='urbz-proof-'), 'pk.json')
    json.dump([['poke', '0x0214188C=' + slots.hex()], ['poke', '0x02141338=%02x' % min(8, len(pets))], ['wait', 30],
               ["touch", 236, 166, 8], ["wait", 90], ["touch", 84, 75, 8], ["wait", 90], ["shot", "pockets"]], open(sc, 'w'))
    out = run(VERIFY + ['ram', rom, '--city', '--frames', '1', '--script', sc])
    ev = out.strip().splitlines()[-1].split('evidence: ')[-1]
    for f in glob.glob(os.path.join(ev, '*pockets.png')):
        shutil.copy(f, os.path.join(OUT, 'pets-icons.png'))
    srcs = _sources('aptpets')
    ok = (len(set(models)) == len(models) and min(models) >= 633) if srcs else True
    return ok, 'model numbers %s%s; build/proofs/pets-icons.png' % (
        models, '' if srcs else ' (no sources.json: drawn pets keep the chicken icon)')


def p_pets_menu():
    """Talking to a pet (Phase 9): walk up to it and press A: the game's question box asks "What do you want
    to do?" Pet / Play / Feed / Put in Pocket. Pet: you kneel and pet it (the game's petting animations
    0x4E-0x50), it plays its "petted" action, it gets happier, and you stand up again. Put in Pocket: it goes
    back to Pockets as its object and leaves "my pets". From the apartment save, the Puppy just placed in
    front of you (build/proofs/pets-menu-*.png)."""
    rom = build('pets-menu', [os.path.join(KIT, 'mods', 'pets')])[0]
    sav = os.path.join(KIT, 'verify', 'saves', 'apartment.sav')
    load = json.load(open(os.path.join(KIT, 'verify', 'scripts', 'loadgame.json'))) + [['press', 'B', 6], ['wait', 60]]
    place = _pocket_place(386, ['DOWN'] * 3)[:-1] + [['wait', 20]]
    work = tempfile.mkdtemp(prefix='urbz-proof-')
    res = {}
    for name, steps in (('pet', [['press', 'A', 4], ['wait', 40], ['shot', 'menu'], ['press', 'A', 4], ['wait', 60],
                                 ['shot', 'petting'], ['wait', 400], ['shot', 'after']]),
                        ('pocket', [['press', 'A', 4], ['wait', 40]] + [['press', 'DOWN', 4], ['wait', 10]] * 3 +
                         [['press', 'A', 4], ['wait', 120]])):
        p = os.path.join(work, name + '.json')
        json.dump(load + place + steps, open(p, 'w'))
        out = run(VERIFY + ['ram', rom, '--sav', sav, '--script', p, '--frames', '30', '--read', HEAP_SCAN,
                            '--read', '0x02141338:1', '--read', '0x0214188C:6'])
        vals = {l.split(' = ')[0].strip(): bytes.fromhex(l.split(' = ')[1].strip()) for l in out.splitlines() if ' = ' in l}
        heap = vals[HEAP_SCAN]
        res[name] = (_pets_stats(heap), sorted(k for _, k in critters(heap) if k >= 7), vals['0x02141338:1'][0],
                     struct.unpack_from('<H', vals['0x0214188C:6'])[0], out.strip().splitlines()[-1].split('evidence: ')[-1])
    st, kinds, _, _, ev = res['pet']
    for f in glob.glob(os.path.join(ev, '*.png')):
        for n in ('menu', 'petting', 'after'):
            if f.endswith('_%s.png' % n):
                shutil.copy(f, os.path.join(OUT, 'pets-menu-%s.png' % n))
    happy = (st['mood0'] >> 8) & 0xFF
    pet_ok = st['talks'] == 1 and st['last_pick'] == 1 and st['actions_done'] == 1 and happy > 80 and kinds == [7]
    st2, kinds2, count2, slot2, _ = res['pocket']
    pocket_ok = st2['last_pick'] == 4 and kinds2 == [] and count2 == 1 and slot2 == 386 and st2['n'] == 0
    return pet_ok and pocket_ok, 'Pet: menu opened %d, picked %d, done %d, happiness 80 -> %d; Put in Pocket: ' \
        'picked %d, pet critters left %s, Pockets %d item(s), first %d, my pets %d; build/proofs/pets-menu-*.png' % (
            st['talks'], st['last_pick'], st['actions_done'], happy, st2['last_pick'], kinds2, count2, slot2, st2['n'])


PHONE_AT = (24, 0, 6)                               # where the player points at the home's phone (205)


def p_phone_screen():
    """The phone's touch screen (mods/phone; docs/systems.md "Object touch screens"). At home, the phone, A,
    Call Friend: instead of the box of 4 names, both screens switch the way the Mixer's do (top state 37,
    bottom state 31, both in mode 7), and the bottom one looks like Pockets: Pockets' panel (BG1 map 27 with
    the squares laid out 7 x 2), the city menu's frame (BG3) and the text on BG0, in Pockets' own colours (all
    16 BG palette rows as the real Pockets has them). With sixteen people known (by pokes): 14 faces, the arrow
    right of the name shows the other 2; touching
    the first face twice goes back to the city (bottom 34) and the game makes the
    call: the top screen shows its answer box (state 2) with a string 1057+. A second run: Invite a Friend Over, then the red
    arrow hangs up (back to the city, no message). The D-pad moves the selection (7 across, 2 down, left / right
    and R / L go on to the other page) and A calls; two touches on the same face call; someone with a negative
    relationship who was the last one called is left out of the list (as in the game) and nothing breaks.
    The selection frame follows the selection (its UI sprite slots are moved to the squares while the screen is
    open and put back after). The text box shows the Rep Group's relationship bar (an entity made with the
    screen and freed when it goes) and the Beads. No run touches address 0x08-0x17 (a null button: melonDS
    froze there). build/proofs/phone-screen-*.png"""
    import urbz_verify as V
    rom, log = build('phone-screen', [os.path.join(KIT, 'mods', 'phone')])[:2]
    base = int(re.search(r'code mod phone: .* at ([0-9a-f]{8})', log).group(1), 16)
    sym = json.load(open(os.path.join(KIT, 'mods', 'phone', 'code', 'build', 'patch.json')))['symbols']
    state = V.city_state(os.path.abspath(rom))
    pts = json.load(open(V.AREAS_JSON))['areas'][68]['entry_points']
    job = lambda script, snap: {'rom': os.path.abspath(rom), 'out': tempfile.mkdtemp(prefix='urbz-proof-'),
                                'tag': 'snap', 'poke': [], 'state': state, 'goto': (68, pts[0]['id'] if pts else 0),
                                'script': [['wait', 60]] + script, 'snap': snap}
    res = V.run_child(job([['shot', 'x']], [MEM_HI]), timeout=600)
    w = _world_full(open(res['snaps'][0][1][0], 'rb').read())
    pl = [e for e in w if e[1] == 0][0]
    ob = [e for e in w if e[1] == 5 and e[2] == 205][0]
    x, y = ob[3] + PHONE_AT[0], ob[4] + PHONE_AT[1]
    stand = [['poke', '0x%08X=%s' % (pl[0] + 0x18, struct.pack('<iiii', x << 16, y << 16, x << 16, y << 16).hex())],
             ['poke', '0x%08X=%02x' % (pl[0] + 0x12, PHONE_AT[2])], ['wait', 10],
             ['press', 'A', 6], ['wait', 60], ['press', 'A', 6], ['wait', 240]]          # menu: Make a Call
    snap = ['0x027C0000:0x200', '0x02146EB8:2', '0x%08X:0x38' % (base + sym['face']),   # the 14 faces
            '0x%08X:1' % (base + sym['last_id']), '0x%08X:1' % (base + sym['sel']), '0x02148F44:1',
            '0x%08X:4' % (base + sym['bar']),                          # the relationship bar (entity)
            '0x02142084:4', '0x02300000:0x100000',                    # the selection frame (button 8)
            '0x%08X:1' % (pl[0] + 0xC7),                               # the player's animation
            '0x%08X:4' % (base + sym['bead']), '0x02100000:0x100000',  # the Beads picture (entity) and its memory
            '0x020CAE0C:0x70',                                         # ui_slot_pos of slots 0xB0-0xBD
            '0x04001000:0x10', '0x0620D800:0x800', '0x05000400:0x200'] # bottom BG controls, Pockets' panel map, BG colours
    # sixteen people known (31-46, Kris among them; relationship 20; one s8 per person, 4 bytes apart from
    # 0x02141154): two pages, 14 + 2
    known = [['poke', '0x%08X=14' % (0x02141154 + 4 * k)] for k in range(16)]

    def states(f):
        d = open(f, 'rb').read()
        st = lambda s, o: struct.unpack_from('<I', d, o + 0x8C * s)[0]
        return st(0, 0x70), st(0, 0x74), st(1, 0x70), st(1, 0x74)

    def frame_at(fp, fm):                      # where the selection frame is drawn (x, y), or None
        c = struct.unpack('<I', open(fp, 'rb').read())[0]
        if not 0x02300000 <= c < 0x02400000:
            return None
        m = open(fm, 'rb').read()
        x, y = struct.unpack_from('<ii', m, c - 0x02300000 + 0x18)
        return x >> 16, y >> 16

    def faces(f):
        return sum(1 for k in range(14) if struct.unpack_from('<I', open(f, 'rb').read(), 4 * k)[0])

    def look(fr, fm, fp):                      # Pockets' look: BG controls, the 7 x 2 squares, Pockets' colours
        r, m = open(fr, 'rb').read(), open(fm, 'rb').read()
        cnt = struct.unpack_from('<4H', r, 8)
        tile = lambda row, c: struct.unpack_from('<H', m, 2 * (32 * row + c))[0]
        # on an inside row (map row 4): plain at column 1, the left edge at 2, the same edge between two squares
        # at 6, 10 ... 26, the right edge at 30 (Pockets' own panel has a gap at columns 9-12)
        edges = len(set(tile(4, 6 + 4 * k) for k in range(6))) == 1 and tile(4, 2) != tile(4, 1) \
            and tile(4, 30) != tile(4, 6)
        return (cnt[0], cnt[1], cnt[3]) == (0x1C09, 0x1B02, 0x1F11) and edges and \
            open(fp, 'rb').read() == POCKETS_BG_COLOURS[0]

    def slots(f):                              # slots 0xB0-0xBD: (x, y) of each
        d = open(f, 'rb').read()
        return [struct.unpack_from('<hh', d, 8 * k) for k in range(14)]

    # the real Pockets' BG colours (the bag, then Pockets, in the same game) for look(): the Mixer's enter puts
    # its own there first, and Pockets' panel showed in them (seen on the owner's melonDS)
    POCKETS_BG_COLOURS = []
    rp = V.run_child({'rom': os.path.abspath(rom), 'out': tempfile.mkdtemp(prefix='urbz-proof-'), 'tag': 'snap',
                      'poke': [], 'state': state, 'snap': ['0x05000400:0x200'],
                      'script': [['wait', 60], ['touch', 236, 166, 8], ['wait', 90], ['touch', 84, 75, 8],
                                 ['wait', 90], ['shot', 'pockets']]}, timeout=600)
    POCKETS_BG_COLOURS.append(open(rp['snaps'][0][1][0], 'rb').read())

    def bead_shown(fp, f1, f2):                # the Beads picture: None = not made, else shown (+0xC bit 0)
        e = struct.unpack('<I', open(fp, 'rb').read())[0]
        for lo, f in ((0x02100000, f1), (0x02300000, f2)):
            if lo <= e < lo + 0x100000:
                return bool(struct.unpack_from('<I', open(f, 'rb').read(), e - lo + 0xC)[0] & 1)
        return None
    out, null_hits = {}, {}
    for name, steps in (('call', [['press', 'DOWN', 6], ['wait', 20], ['press', 'A', 6], ['wait', 120],
                                          ['shot', 'open'], ["touch", 236, 94, 6], ['wait', 120], ['shot', 'page2'],
                                          ["touch", 20, 94, 6], ['wait', 120], ['shot', 'back'],
                                          ["touch", 236, 94, 6], ['wait', 120],
                                          ['touch', 36, 36, 6], ['wait', 30], ['shot', 'picked'],
                                          ['touch', 36, 36, 6], ['wait', 240], ['shot', 'after'],
                                          ['press', 'A', 6], ['wait', 120], ['shot', 'hung']]),
                        ('invite', [['press', 'DOWN', 6], ['wait', 20], ['press', 'DOWN', 6], ['wait', 20],
                                    ['press', 'A', 6], ['wait', 120], ['shot', 'open'],
                                    ['touch', 128, 179, 6], ['wait', 240], ['shot', 'after']]),
                        # the D-pad: the first is selected from the start; right, right, down (the 9th), R (next
                        # page), left (back to the 12th), A calls it
                        ('keys', [['press', 'DOWN', 6], ['wait', 20], ['press', 'A', 6], ['wait', 120]] + sum(
                            ([['press', key, 4], ['wait', wt], ['shot', 'k%d' % n]] for n, (key, wt) in enumerate(
                                [('RIGHT', 20), ('RIGHT', 20), ('DOWN', 20), ('R', 90), ('LEFT', 90)])), [])
                         + [['press', 'A', 4], ['wait', 240], ['shot', 'after']]),
                        # person 31 at relationship -20 and the last one called: the game's list leaves them out;
                        # two touches on the first face call the next one
                        ('negative', [['press', 'DOWN', 6], ['wait', 20], ['press', 'A', 6], ['wait', 120],
                                      ['shot', 'open'], ['touch', 36, 36, 6], ['wait', 30], ['shot', 'once'],
                                      ['touch', 36, 36, 6], ['wait', 240], ['shot', 'after']])):
        neg = [['poke', '0x02141154=ec'], ['poke', '0x%08X=1f' % (base + sym['last_id'])]] if name == 'negative' else []
        if name == 'keys':                     # person 32 (the 2nd face) gave you their Beads (bead_given)
            neg = [['poke', '0x0214115A=01']]
        j = job((known if name != 'invite' else []) + neg + stand + steps, snap)
        # a button the game expects but mode 7 lacks is a null pointer (its flags at 0x0C). DeSmuME lets that
        # pass; melonDS and the DS stop (data abort, black screens): any touch of 0x08-0x17 fails the proof
        j['watch'] = ['read:0x8:0x10', 'write:0x8:0x10']
        res = V.run_child(j, timeout=1200)
        null_hits[name] = sum(res.get('watch', {}).get('counts', {}).values())
        byte = lambda f: struct.unpack('b', open(f, 'rb').read(1))[0]
        out[name] = {tag: (states(files[0]), struct.unpack('<H', open(files[1], 'rb').read())[0], faces(files[2]),
                           byte(files[3]) & 0xFF, byte(files[4]), byte(files[5]) & 0xFF,
                           struct.unpack('<I', open(files[6], 'rb').read())[0], frame_at(files[7], files[8]),
                           open(files[9], 'rb').read()[0], bead_shown(files[10], files[11], files[8]),
                           slots(files[12]), look(files[13], files[14], files[15]))
                     for tag, files in res['snaps']}
        for f in glob.glob(os.path.join(j['out'], 'snap_*.png')):
            shutil.copy(f, os.path.join(OUT, 'phone-screen-%s-%s' % (name, os.path.basename(f).split('_', 1)[1])))
    c, i = out['call'], out['invite']
    opened = c['open'][0] == (37, 7, 31, 7) and i['open'][0] == (37, 7, 31, 7)
    paged = c['open'][2] == 14 and c['page2'][0] == (37, 7, 31, 7) and c['page2'][2] == 2 and c['back'][2] == 14
    called = c['after'][0][0] == 2 and c['after'][0][2] == 34 and 1057 <= c['after'][1] < 1144   # 2: the answer's box
    hung = i['after'][0][0] == 1 and i['after'][0][2] == 34
    no_null = not any(null_hits.values())
    k, ng = out['keys'], out['negative']
    keys = [k['k%d' % n][4] for n in range(5)] == [1, 2, 9, 0, 13] and k['after'][0][0] == 2 and k['after'][3] == 44
    bar = all(k['k%d' % n][6] for n in range(5)) and not k['after'][6]    # made with the screen, freed when it goes
    # the Beads under the bar only for person 32 (selection 1 on page 1); freed with the screen
    beads = [k['k%d' % n][9] for n in range(5)]
    bead_ok = beads == [True, False, False, False, False] and k['after'][9] is None
    # the frame on the square selected: 32 px apart from (36, 36), 7 across
    sq = lambda q: (36 + 32 * (q % 7), 36 + 32 * (q // 7))
    frames = [k['k%d' % n][7] for n in range(5)]
    framed = frames == [sq(q) for q in (1, 2, 9, 0, 13)]
    # Pockets' look while open; the squares' slots moved while open and the game's own back after (the
    # Mixer's 8 squares and its blender's)
    game_slots = [(23 + 32 * (q % 4), 38 + 32 * (q // 4)) for q in range(8)] + [(209, 49), (209, 81), (209, 113), (208, 93), (206, 80), (208, 151)]
    pockets = c['open'][11] and k['k3'][11] and c['open'][10] == [sq(q) for q in range(14)] and \
        c['after'][10] == game_slots and i['after'][10] == game_slots
    # back in the city the player picks up the home phone (the game's own animation 0x51), holds it while the
    # answer is shown, then puts it down (stands, 0x04)
    on_phone = c['after'][8] == 0x51 and k['after'][8] == 0x51 and c['hung'][0][0] == 1 and c['hung'][8] == 0x04
    neg = ng['open'][5] == 15 and ng['open'][4] == 0 and ng['once'][0] == (37, 7, 31, 7) and         ng['after'][0][0] == 2 and ng['after'][3] == 32
    return opened and paged and called and hung and no_null and keys and neg and bar and framed and on_phone and bead_ok \
        and pockets, 'Pockets look while open %s, squares\' slots while open %s, after %s; ' % (
            c['open'][11], c['open'][10] == [sq(q) for q in range(14)], c['after'][10] == game_slots) + \
        'Beads shown for the D-pad selections %s, after %s; ' % (beads, k['after'][9]) + 'open (top state, mode, bottom state, mode): call %s, ' \
        'invite %s; faces: page 1 %d, page 2 %d; after two touches %s with the answer string %d; after ' \
        'hanging up %s; touches of 0x08-0x17 (a null button): %s; D-pad selections %s, A called %d; with person 31 '         'at -20 and last called: %d listed, selection %d, two touches called %d; relationship bar while open %s, '         'after %s; selection frame at %s; player animation during the answer %02x / %02x, after it %02x' % (
            c['open'][0], i['open'][0], c['open'][2], c['page2'][2], c['after'][0], c['after'][1], i['after'][0],
            null_hits, [k['k%d' % n][4] for n in range(5)], k['after'][3], ng['open'][5], ng['open'][4],
            ng['after'][3], all(k['k%d' % n][6] for n in range(5)), bool(k['after'][6]), frames, c['after'][8],
            k['after'][8], c['hung'][8])


def p_cellphone():
    """The Cellphone (mods/cellphone, with mods/phone): a 5th Urb Info button in the middle (128,88) uses the
    phone wherever the player is (the city save: a street, no phone there). Away from home the phone's only
    choice is Call Friend, so there is no question box (2026-11-20, owner): the touch opens the faces at once.
    Real touches: Urb Info shows 5 buttons; Cellphone opens top 37 / bottom 31 in mode 7 with 11 faces (11 people
    known) within 90 frames, the top screen never showing the question box (state 2) on the way; two touches on the first face: the game's answer box (top state 2), the player holding the phone
    (animation 0x51) on the same spot; after the answer they put it down (0x04) and the city is back.
    No touch of 0x08-0x17 (a null button). With the Phone mod switched off, the button uses the game's own box
    of names instead (top state 2, no faces; proof cellphone-alone makes the call that way) and Urb Info stays
    open with its buttons. The button shows mods/cellphone/icon.png (every opaque pixel, in the city screenshot).
    build/proofs/cellphone-*.png"""
    import urbz_verify as V
    rom, log = build('cellphone', [os.path.join(KIT, 'mods', 'phone'), os.path.join(KIT, 'mods', 'cellphone')])[:2]
    base = int(re.search(r'code mod phone: .* at ([0-9a-f]{8})', log).group(1), 16)
    face = base + json.load(open(os.path.join(KIT, 'mods', 'phone', 'code', 'build', 'patch.json')))['symbols']['face']
    state = V.city_state(os.path.abspath(rom))
    known = [['poke', '0x%08X=14' % (0x02141154 + 4 * k)] for k in range(10)]
    snap = ['0x027C0000:0x200', '0x%08X:0x38' % face, MEM_HI]
    call = [['wait', 60], ['shot', 'city'], ['touch', 128, 88, 6]] + [['wait', 6], ['shot', 'menu']] * 15 + [
            ['wait', 60], ['shot', 'open'],
            ['touch', 36, 36, 6], ['wait', 30], ['touch', 36, 36, 6]] + \
        [['press', 'RIGHT', 4], ['wait', 1]] * 20 + [['shot', 'soon'], ['wait', 160], ['shot', 'answer'],
         ['press', 'A', 6], ['wait', 120], ['shot', 'hung'], ['press', 'RIGHT', 40], ['wait', 10], ['shot', 'walk']]
    off = [['poke', core_request(rom, 0, 0)], ['wait', 60], ['touch', 128, 88, 6], ['wait', 150], ['shot', 'off']]
    out, null_hits, tops = {}, {}, []
    for name, steps in (('call', known + call), ('off', known + off)):
        j = {'rom': os.path.abspath(rom), 'out': tempfile.mkdtemp(prefix='urbz-proof-'), 'tag': 'snap', 'poke': [],
             'state': state, 'script': steps, 'snap': snap, 'watch': ['read:0x8:0x10', 'write:0x8:0x10']}
        res = V.run_child(j, timeout=900)
        null_hits[name] = sum(res.get('watch', {}).get('counts', {}).values())
        for tag, files in res['snaps']:
            d = open(files[0], 'rb').read()
            if tag == 'menu':                  # every 6 frames after the touch: the top screen's states
                tops.append(struct.unpack_from('<I', d, 0x70)[0])
            st = lambda s, o: struct.unpack_from('<I', d, o + 0x8C * s)[0]
            faces = sum(1 for k in range(14) if struct.unpack_from('<I', open(files[1], 'rb').read(), 4 * k)[0])
            pl = [e for e in _world_full(open(files[2], 'rb').read()) if e[1] == 0]
            out[tag] = ((st(0, 0x70), st(0, 0x74), st(1, 0x70), st(1, 0x74)), faces,
                        (pl[0][3], pl[0][4], pl[0][7], pl[0][5]) if pl else None)
        for f in glob.glob(os.path.join(j['out'], 'snap_*.png')):
            shutil.copy(f, os.path.join(OUT, 'cellphone-%s' % os.path.basename(f).split('_', 1)[1]))
    city, menu, opn, ans, hung, offs = out['city'], out['menu'], out['open'], out['answer'], out['hung'], out['off']
    no_box = 2 not in tops and menu[0] == (37, 7, 31, 7)   # straight to the faces, never the question box
    opened = opn[0] == (37, 7, 31, 7) and opn[1] == 11
    called = ans[0][0] == 2 and ans[0][2] == 34 and ans[2] and ans[2][2] == 0x51
    same_spot = city[2] and ans[2] and abs(ans[2][0] - city[2][0]) <= 2 and abs(ans[2][1] - city[2][1]) <= 2
    put_down = hung[0][0] == 1 and hung[0][2] == 34 and hung[2] and hung[2][2] == 0x04
    # owner 2026-11-20: the answer came late and the Sim could walk off before it. Now: the answer is up within
    # 100 frames of the second touch (it was ~144), the D-pad held all that time moves nobody (state 0), and
    # after hanging up the Sim walks again (state 0x10, the D-pad moves them)
    soon, walk = out['soon'], out['walk']
    quick = soon[0][0] == 2 and soon[2] and soon[2][3] == 0 and soon[2][:2] == ans[2][:2]
    free = hung[2] and hung[2][3] == 0x10 and walk[2] and walk[2][:2] != hung[2][:2]
    refused = offs[0][0] == 2 and offs[0][2] == 34 and offs[1] == 0      # the game's box, not the faces
    # The button's picture: mods/cellphone/icon.png (mod.json "urb_info_icon", frame 4 of Urb Info's sheet),
    # centred on (128, 88) of the bottom screen: every opaque pixel on screen in its own colour.
    from PIL import Image
    sc = Image.open(os.path.join(OUT, 'cellphone-city.png')).convert('RGB')
    ic = Image.open(os.path.join(KIT, 'mods', 'cellphone', 'icon.png')).convert('RGBA')
    px = [((x, y), c[:3]) for y in range(32) for x in range(32) for c in [ic.getpixel((x, y))] if c[3] >= 128]
    pic = sum(1 for (x, y), c in px
              if max(abs(a - b) for a, b in zip(sc.getpixel((112 + x, 192 + 72 + y)), c)) <= 12)
    # Phone mod off: Urb Info stays open, its button still drawn (owner's report 2026-11-20: it vanished).
    so = Image.open(os.path.join(OUT, 'cellphone-off.png')).convert('RGB')
    kept = sum(1 for (x, y), c in px
               if max(abs(a - b) for a, b in zip(so.getpixel((112 + x, 192 + 72 + y)), c)) <= 12)
    refused = refused and kept == len(px)
    ok = no_box and opened and called and same_spot and put_down and refused and not any(null_hits.values()) and pic == len(px) \
        and quick and free
    return ok, '100 frames after the call, D-pad held: top state %d, player %s; after hanging up %s, then the D-pad: %s; ' % (
        soon[0][0], soon[2], hung[2], walk[2]) + 'icon.png on screen: %d/%d pixels; top states after the touch %s (2 = the question box); ' \
        'open (top state, mode, bottom state, mode) %s with %d faces; ' \
        'after two touches %s, player %s (was %s); after the answer %s, player %s; Phone mod off: %s (2 = the game box), Urb Info still open (%d/%d icon pixels); ' \
        'touches of 0x08-0x17: %s' % (pic, len(px), tops, opn[0], opn[1], ans[0], ans[2], city[2], hung[0], hung[2],
                                      offs[0], kept, len(px), null_hits)


def p_cellphone_alone():
    """The Cellphone with no Phone mod in the ROM (owner 2026-11-20: it must not depend on it). On a street (the
    city save, 10 people known): Cellphone picks up (0x51), then the game's own box of 4 names (top state 2;
    away from home Call Friend is the only choice, so no question box first); DOWN, A (the first name; item 0
    is "next"): the game's answer (top state 2, a string of phone_call: 1057-1147), holding the phone; A, and
    they put it down (0x04) and the city is back (top 1). build/proofs/cellphone-alone-*.png"""
    import urbz_verify as V
    rom = build('cellphone-alone', [os.path.join(KIT, 'mods', 'cellphone')])[0]
    state = V.city_state(os.path.abspath(rom))
    known = [['poke', '0x%08X=14' % (0x02141154 + 4 * k)] for k in range(10)]
    steps = known + [['wait', 60], ['touch', 128, 88, 6], ['wait', 90], ['shot', 'names'], ['press', 'DOWN', 6],
                     ['wait', 20], ['press', 'A', 6], ['wait', 90], ['shot', 'answer'], ['press', 'A', 6],
                     ['wait', 120], ['shot', 'hung']]
    j = {'rom': os.path.abspath(rom), 'out': tempfile.mkdtemp(prefix='urbz-proof-'), 'tag': 'snap', 'poke': [],
         'state': state, 'script': steps, 'snap': ['0x027C0000:0x200', '0x02146EB8:2', MEM_HI]}
    res = V.run_child(j, timeout=900)
    out = {}
    for tag, files in res['snaps']:
        d = open(files[0], 'rb').read()
        pl = [e for e in _world_full(open(files[2], 'rb').read()) if e[1] == 0]
        out[tag] = (struct.unpack_from('<I', d, 0x70)[0], struct.unpack('<H', open(files[1], 'rb').read())[0],
                    pl[0][7] if pl else None)
    for f in glob.glob(os.path.join(j['out'], 'snap_*.png')):
        shutil.copy(f, os.path.join(OUT, 'cellphone-alone-%s' % os.path.basename(f).split('_', 1)[1]))
    nm, ans, hung = out['names'], out['answer'], out['hung']
    ok = nm[0] == 2 and nm[2] == 0x51 and ans[0] == 2 and 1057 <= ans[1] <= 1147 and ans[2] == 0x51         and hung[0] == 1 and hung[2] == 0x04
    return ok, '(top state, string, player animation): names box %s, answer %s, after %s' % (nm, ans, hung)


def p_pay_phone():
    """A phone away from home (mods/phone): the pay phone (206) in Urbania Park (19) offers only Call Friend, so
    there is no question box (owner 2026-11-20): Make a Call opens the faces once the Sim has picked up. The
    player stands at (16, 16) from the pay phone facing 0 (a spot where the game points at it: found as
    research/objects/face_scan.py does), with 1,000 Simoleons (it costs money) and 10 people known; A, A
    (Make a Call); the top screen, every 6 frames for 240 frames, once the menu has gone (state 1, the city),
    never shows the question box (state 2), and
    the faces screen opens (top 37 / bottom 31, mode 7) with 11 faces. build/proofs/pay-phone-*.png"""
    import urbz_verify as V
    rom, log = build('pay-phone', [os.path.join(KIT, 'mods', 'phone')])[:2]
    base = int(re.search(r'code mod phone: .* at ([0-9a-f]{8})', log).group(1), 16)
    face = base + json.load(open(os.path.join(KIT, 'mods', 'phone', 'code', 'build', 'patch.json')))['symbols']['face']
    state = V.city_state(os.path.abspath(rom))
    pts = json.load(open(V.AREAS_JSON))['areas'][19]['entry_points']
    job = lambda script, snap: {'rom': os.path.abspath(rom), 'out': tempfile.mkdtemp(prefix='urbz-proof-'),
                                'tag': 'snap', 'poke': [], 'state': state, 'goto': (19, pts[0]['id'] if pts else 0),
                                'script': [['wait', 60]] + script, 'snap': snap}
    w = _world_full(open(V.run_child(job([['shot', 'x']], [MEM_HI]), timeout=600)['snaps'][0][1][0], 'rb').read())
    pl = [e for e in w if e[1] == 0][0]
    ob = max((e for e in w if e[1] == 5 and e[2] == 206), key=lambda e: e[3])   # by the houses (1152, 456)
    x, y = ob[3] + 16, ob[4] + 16
    script = [['poke', '0x02141124=e8030000']] + \
        [['poke', '0x%08X=14' % (0x02141154 + 4 * k)] for k in range(10)] + \
        [['poke', '0x%08X=%s' % (pl[0] + 0x18, struct.pack('<iiii', x << 16, y << 16, x << 16, y << 16).hex())],
         ['poke', '0x%08X=00' % (pl[0] + 0x12)], ['wait', 10], ['press', 'A', 6], ['wait', 60], ['shot', 'menu'],
         ['press', 'A', 6]] + [['wait', 6], ['shot', 't']] * 40 + [['shot', 'open']]
    j = job(script, ['0x027C0000:0x200', '0x%08X:0x38' % face])
    res = V.run_child(j, timeout=900)
    seq = []
    for tag, files in res['snaps']:
        d = open(files[0], 'rb').read()
        st = lambda s, o: struct.unpack_from('<I', d, o + 0x8C * s)[0]
        seq.append((tag, (st(0, 0x70), st(0, 0x74), st(1, 0x70), st(1, 0x74)),
                    sum(1 for k in range(14) if struct.unpack_from('<I', open(files[1], 'rb').read(), 4 * k)[0])))
    for f in glob.glob(os.path.join(j['out'], 'snap_*.png')):
        shutil.copy(f, os.path.join(OUT, 'pay-phone-%s' % os.path.basename(f).split('_', 1)[1]))
    menu, tops, opn = seq[0], [s[1][0] for s in seq[1:-1]], seq[-1]
    after = tops[tops.index(1):] if 1 in tops else [2]       # from when the menu has closed (the city, 1)
    ok = menu[1][0] == 2 and 2 not in after and opn[1] == (37, 7, 31, 7) and opn[2] == 11
    return ok, 'Make a Call menu: top state %d; top states every 6 frames after it %s (2 = a box); then %s with %d ' \
        'faces' % (menu[1][0], tops, opn[1], opn[2])


def p_auto_interact():
    """Auto Interact (mods/auto-interact): A at an object with exactly one choice does it at once. In Urbania
    Park (19) the pay phone (206) has one choice (Make a Call; the Sim has 1,000 Simoleons and knows 10 people, as in pay-phone). The player stands at (16, 16) from it facing 0
    (as pay-phone) and presses A once. Vanilla: the question box is up 8 frames later (top state 2, the
    game's choice list holds 1 entry). With the mod: no box (top state 1 at the same moment; the phone's own box of names comes later, when the Sim has walked up), the Sim has left
    the standing state 0x10 (walking to the phone), the mod counted a skipped box and no asked one. Control:
    a chair at home (Sit, Put in Pocket, Move = 3 choices): the box still opens with the mod
    (top state 2) and the mod counted it as asked. build/proofs/auto-interact-*.png"""
    import urbz_verify as V
    mod = os.path.join(KIT, 'mods', 'auto-interact')
    van = build('auto-interact-vanilla', [])[0]
    rom, log = build('auto-interact', [mod])[:2]
    base = int(re.search(r'code mod auto-interact: .* at ([0-9a-f]{8})', log).group(1), 16)
    sym = base + json.load(open(os.path.join(mod, 'code', 'build', 'patch.json')))['symbols']['auto_interact']
    pts = json.load(open(V.AREAS_JSON))['areas'][19]['entry_points']

    def street(r, tag):
        state = V.city_state(os.path.abspath(r))
        job = lambda script, snap: {'rom': os.path.abspath(r), 'out': tempfile.mkdtemp(prefix='urbz-proof-'),
                                    'tag': 'snap', 'poke': [], 'state': state,
                                    'goto': (19, pts[0]['id'] if pts else 0), 'script': [['wait', 60]] + script,
                                    'snap': snap}
        w = _world_full(open(V.run_child(job([['shot', 'x']], [MEM_HI]), timeout=600)['snaps'][0][1][0], 'rb').read())
        pl = [e for e in w if e[1] == 0][0]
        ob = max((e for e in w if e[1] == 5 and e[2] == 206), key=lambda e: e[3])
        x, y = ob[3] + 16, ob[4] + 16
        script = [['poke', '0x02141124=e8030000']] +             [['poke', '0x%08X=14' % (0x02141154 + 4 * k)] for k in range(10)] +             [['poke', '0x%08X=%s' % (pl[0] + 0x18, struct.pack('<iiii', x << 16, y << 16, x << 16, y << 16).hex())],
             ['poke', '0x%08X=00' % (pl[0] + 0x12)], ['wait', 10], ['shot', 'before'], ['press', 'A', 6],
             ['wait', 8], ['shot', 'after']]
        j = job(script, ['0x027C0000:0x200', '0x%08X:0x10' % (pl[0] + 0x100), '0x%08X:16' % sym, '0x02141124:4'])
        res = V.run_child(j, timeout=900)
        d = open(res['snaps'][-1][1][0], 'rb').read()
        pls = open(res['snaps'][-1][1][1], 'rb').read()
        cnt = struct.unpack('<4I', open(res['snaps'][-1][1][2], 'rb').read())
        for f in glob.glob(os.path.join(j['out'], 'snap_*.png')):
            shutil.copy(f, os.path.join(OUT, 'auto-interact-%s-%s' % (tag, os.path.basename(f).split('_', 1)[1])))
        return struct.unpack_from('<I', d, 0x70)[0], pls[4], cnt[1], cnt[2], struct.unpack('<I', open(res['snaps'][-1][1][3], 'rb').read())[0]

    v_top, v_pl, _, _, v_gold = street(van, 'vanilla')
    m_top, m_pl, skipped, asked, m_gold = street(rom, 'mod')
    r, ev = use_object(rom, 136, CHAIR_AT, ['A'], [['wait', 30]], reads=['0x027C0000:0x200', '0x%08X:16' % sym])
    c_top = struct.unpack_from('<I', r['0x027C0000:0x200'], 0x70)[0]
    c_skipped, c_asked = struct.unpack('<4I', r['0x%08X:16' % sym])[1:3]
    ok = (v_top == 2 and m_top == 1 and m_pl != 0x10 and skipped >= 1 and asked == 0 and v_gold == 1000 and m_gold < 1000
          and c_top == 2 and c_asked >= 1 and c_skipped == 0)
    return ok, 'pay phone, A once, 8 frames later: vanilla top state %d (2 = the box), player state 0x%02X; with '         'the mod top state %d, player state 0x%02X (0x10 = standing), boxes skipped %d, asked %d, Simoleons %d (vanilla %d: the phone is paid only once used); control, a home '         'chair (3 choices): top state %d, skipped %d, asked %d' % (v_top, v_pl, m_top, m_pl, skipped, asked, m_gold, v_gold,
                                                                  c_top, c_skipped, c_asked)


PET_ACTIONS = ['stand', 'walk', 'sit', 'lie', 'sleep', 'sniff', 'play', 'eat', 'happy', 'sad', 'petted', 'scratch',
               'bedsleep', 'bedlie']


def p_pets_life():
    """A life of their own (Phase 9): code/pets-kit runs each pet: it wanders as before and now and then does
    something of its own (sniff, sit, scratch, lie down, play...), sleeps at night, and comes to greet you
    when you come home. From the apartment save: the Puppy placed by day, 4,000 frames: several different
    actions; the same at 23:30: it sleeps or lies down; out to Urbania Park and back: it greets you."""
    rom = build('pets-life', [os.path.join(KIT, 'mods', 'pets')])[0]
    work = tempfile.mkdtemp(prefix='urbz-proof-')
    sav = os.path.join(KIT, 'verify', 'saves', 'apartment.sav')
    night = os.path.join(work, 'night.sav')
    run([sys.executable, os.path.join(KIT, 'kit', 'urbz_save.py'), 'set', sav, night, '--clock', '23:30'])
    load = json.load(open(os.path.join(KIT, 'verify', 'scripts', 'loadgame.json'))) + [['press', 'B', 6], ['wait', 60]]
    place = _pocket_place(386, ['DOWN'] * 3)

    def stats(script, s):
        p = os.path.join(work, 's.json')
        json.dump(script, open(p, 'w'))
        out = run(VERIFY + ['ram', rom, '--sav', s, '--script', p, '--frames', '30', '--read', HEAP_SCAN])
        return _pets_stats(bytes.fromhex([l for l in out.splitlines() if ' = ' in l][0].split(' = ')[1].strip()))
    day = stats(load + place + [['wait', 4000]], sav)
    nite = stats(load + place + [['wait', 900]], night)
    home = stats(load + place + _area_goto(19) + _area_goto(22) + [['wait', 300]], sav)
    did = [a for k, a in enumerate(PET_ACTIONS) if day['act_mask'] >> k & 1]
    slept = [a for k, a in enumerate(PET_ACTIONS) if nite['act_mask'] >> k & 1]
    ok = len(did) >= 3 and slept and set(slept) <= {'sleep', 'lie'} and home['greets'] >= 1
    return ok, 'by day (4,000 frames): %d actions: %s; at 23:30: %s; coming home: greeted %d time(s)' % (
        day['acts'], ', '.join(did), ', '.join(slept) or 'nothing', home['greets'])


def p_pets_needs():
    """Light needs (Phase 9; rates 2026-10-09: one treat a day is enough, Jonathan): hunger and happiness (0-100)
    go down with the game clock, 1 every 20 minutes awake (40 asleep); a hungry or unhappy pet mopes (sad, sits,
    lies about); Feed with Pet Treats (396) in Pockets uses one and gives 60; Feed without treats is refused.
    Clock: tests/mods/fast-clock (a game minute per tick) from 07:00, so it stays day."""
    fast = build('pets-needs', [os.path.join(KIT, 'mods', 'pets'), os.path.join(TESTS, 'mods', 'fast-clock')])[0]
    rom = build('pets-menu', [os.path.join(KIT, 'mods', 'pets')])[0]
    work = tempfile.mkdtemp(prefix='urbz-proof-')
    sav = os.path.join(KIT, 'verify', 'saves', 'apartment.sav')
    morning = os.path.join(work, 'morning.sav')
    run([sys.executable, os.path.join(KIT, 'kit', 'urbz_save.py'), 'set', sav, morning, '--clock', '07:00'])
    load = json.load(open(os.path.join(KIT, 'verify', 'scripts', 'loadgame.json'))) + [['press', 'B', 6], ['wait', 60]]
    place = _pocket_place(386, ['DOWN'] * 3)[:-1] + [['wait', 20]]
    feed = [['press', 'A', 4], ['wait', 40], ['press', 'DOWN', 4], ['wait', 10], ['press', 'DOWN', 4], ['wait', 10],
            ['press', 'A', 4], ['wait', 300]]
    treats = [['poke', '0x0214188C=' + struct.pack('<HI', 396, 0).hex()], ['poke', '0x02141338=01'], ['wait', 10]]
    syms = json.load(open(os.path.join(KIT, 'code', 'pets-kit', 'build', 'patch.json')))['symbols']

    def run_(r, s, script):
        p = os.path.join(work, 's.json')
        json.dump(script, open(p, 'w'))
        out = run(VERIFY + ['ram', r, '--sav', s, '--script', p, '--frames', '30', '--read', HEAP_SCAN,
                            '--read', '0x02141338:1', '--read', '0x0214112C:4'])
        vals = {l.split(' = ')[0].strip(): bytes.fromhex(l.split(' = ')[1].strip()) for l in out.splitlines() if ' = ' in l}
        heap = vals[HEAP_SCAN]
        k = heap.find(struct.pack('<I', 0x53544550))
        mine = 0x0214DE20 + k - syms['pets_stats'] + syms['mine']
        hh, mm = vals['0x0214112C:4'][2], vals['0x0214112C:4'][3]
        return _pets_stats(heap), vals['0x02141338:1'][0], mine, hh * 60 + mm
    mood = lambda st: (st['mood0'] & 0xFF, (st['mood0'] >> 8) & 0xFF)
    _, _, _, t0 = run_(fast, morning, load + place)
    day, _, mine, t1 = run_(fast, morning, load + place + [['wait', 1200]])
    h0, f0 = mood(day)
    minutes = t1 - t0
    expect = 80 - minutes // 20
    # moping: hunger 10 (mine[0].hunger, mypet_t +9; this build's address)
    _, _, mine, _ = run_(rom, sav, load + place)
    hungry, _, _, _ = run_(rom, sav, load + place + [['poke', '0x%08X=0a' % (mine + 9)], ['wait', 900]])
    mopes = [a for k, a in enumerate(PET_ACTIONS) if hungry['act_mask'] >> k & 1]
    fed, left, _, _ = run_(rom, sav, load + place + [['poke', '0x%08X=1e' % (mine + 9)]] + treats + feed)
    no_treats, _, _, _ = run_(rom, sav, load + place + feed)
    h1, _ = mood(fed)
    h2, _ = mood(no_treats)
    ok = abs(h0 - expect) <= 2 and abs(f0 - expect) <= 2 and bool(set(mopes) & {'sad', 'sit', 'lie'}) and \
        fed['last_pick'] == 3 and h1 == 90 and left == 0 and no_treats['last_pick'] == 3 and h2 <= 80
    return ok, 'after %d fast minutes by day: hunger 80 -> %d, happiness 80 -> %d (expect %d); at hunger 10 it did: %s; ' \
        'Feed with treats at 30: %d, treats left %d; Feed without treats: hunger %d (refused)' % (
            minutes, h0, f0, expect, ', '.join(mopes), h1, left, h2)


SHOP_9 = 0x021414F0       # shop list 9's slots (Bayou Bazaar, the Farmer's Market clerk 15) in pet-shop.sav


def _shop_script(stock):
    """Script steps from verify/saves/pet-shop.sav (standing at the Farmer's Market's Bayou Bazaar clerk): put
    `stock` on the shelf (list 9), step up to the clerk pressing A (the shop opens), double-tap the first
    item once per object (each buy moves the rest up)."""
    load = json.load(open(os.path.join(KIT, 'verify', 'scripts', 'loadgame.json'))) + [['press', 'B', 6], ['wait', 60]]
    slots = b''.join(struct.pack('<HI', o, 0) for o in stock)
    s = load + [['poke', '0x%08X=%s' % (SHOP_9, slots.hex())], ['wait', 10]]
    s += [['press', 'UP', 6], ['press', 'LEFT', 6], ['wait', 10]]
    s += [['press', 'UP', 4], ['press', 'A', 4], ['wait', 20]] * 8 + [['wait', 30], ['shot', 'shop']]
    for _ in stock:
        s += [['touch', 147, 58, 4], ['wait', 4], ['touch', 147, 58, 4], ['wait', 60]]
    return s + [['shot', 'bought']]


def p_pets_shop():
    """Buying a pet (Phase 9): pets and Pet Treats are sold by the Bayou Bazaar clerk at the Sim Quarter
    Farmer's Market (shop list 9 = clerk id 15 - 6, like the Chicken). From pet-shop.sav (standing at the
    clerk), with the Puppy and treats on today's shelf: step up and press A (the shop opens), double-tap the
    Puppy, then the treats: both in Pockets, $70 paid (build/proofs/pets-shop.png)."""
    rom = build('pets-menu', [os.path.join(KIT, 'mods', 'pets')])[0]
    p = os.path.join(tempfile.mkdtemp(prefix='urbz-proof-'), 'shop.json')
    json.dump(_shop_script([386, 396]), open(p, 'w'))
    out = run(VERIFY + ['ram', rom, '--sav', os.path.join(KIT, 'verify', 'saves', 'pet-shop.sav'), '--script', p,
                        '--frames', '5', '--read', '0x02141338:1', '--read', '0x0214188C:12', '--read', '0x02141124:4'])
    vals = {l.split(' = ')[0].strip(): bytes.fromhex(l.split(' = ')[1].strip()) for l in out.splitlines() if ' = ' in l}
    ev = out.strip().splitlines()[-1].split('evidence: ')[-1]
    for f in glob.glob(os.path.join(ev, '*bought.png')):
        shutil.copy(f, os.path.join(OUT, 'pets-shop.png'))
    n = vals['0x02141338:1'][0]
    items = [struct.unpack_from('<H', vals['0x0214188C:12'], 6 * k)[0] for k in range(min(n, 2))]
    money = struct.unpack('<i', vals['0x02141124:4'])[0]
    ok = sorted(items) == [386, 396] and money == 850 - 70
    return ok, 'Pockets: %s, money $%d (was $850); build/proofs/pets-shop.png' % (items, money)


def p_import_melonds():
    """The imported armchair in melonDS (what Jonathan plays on), with real taps: a game saved at home with
    the chair in Pockets (made in DeSmuME) is loaded in melonDS; Pockets, double-tap the chair, three steps,
    A: the chair stands there, drawn in its own colours. The same steps in DeSmuME give the same picture
    (build/proofs/import-melonds.png)."""
    if not _sources('aptpets'):
        return None, 'skipped: no aptpets in sources.json'
    sys.path.insert(0, os.path.join(KIT, 'verify'))
    import urbz_melon as M
    if not M.available():
        return False, 'melonDS not set up: run verify/melonds_setup.sh (Linux), then rerun this proof'
    rom, _, _ = _import_mod()
    work = tempfile.mkdtemp(prefix='urbz-proof-')
    sav = os.path.join(work, 'home.sav')
    run(VERIFY + ['play', rom, '--city', '--goto', '68', '--script', os.path.join(KIT, 'verify', 'scripts', 'savegame.json'),
                  '--save', os.path.join(work, 'x.dst'), '--export-sav', sav] + sum([['--poke', p] for p in pocket_pokes(440)], []))
    place = json.load(open(place_script([["wait", 30], ["shot", "placed"]])))
    load = [['wait', 600]] + [['press', 'START'], ['wait', 300]] * 4 + [['wait', 300], ['press', 'DOWN', 10],
            ['wait', 60], ['press', 'A', 10], ['wait', 150], ['touch', 220, 117, 15], ['wait', 600], ['shot', 'home']]
    shots = dict(M.run(rom, load + place, sav=sav))
    script = os.path.join(work, 'place.json')
    json.dump(place, open(script, 'w'))
    out = run(VERIFY + ['ram', rom, '--sav', sav, '--script', os.path.join(KIT, 'verify', 'scripts', 'loadgame.json'),
                        '--frames', '1'])
    ref_run = run(VERIFY + ['play', rom, '--sav', sav, '--script', _concat(os.path.join(KIT, 'verify', 'scripts', 'loadgame.json'), script),
                            '--save', os.path.join(work, 'y.dst')])
    ref = glob.glob(os.path.join(sorted(glob.glob(os.path.join(KIT, 'verify', 'evidence', '*-play')))[-1], '*placed.png'))
    from PIL import Image
    a = Image.open(shots['placed']).convert('RGB').crop((0, 0, 256, 192))
    b = Image.open(ref[0]).convert('RGB').crop((0, 0, 256, 192)) if ref else a
    same = sum(1 for p, q in zip(a.tobytes()[::3], b.tobytes()[::3]) if abs(p - q) < 24) / (256 * 192)
    shutil.copy(shots['placed'], os.path.join(OUT, 'import-melonds.png'))
    return bool(ref) and same > 0.9, 'melonDS vs DeSmuME after placing the imported chair: %.1f%% of the top screen the same; ' \
        'build/proofs/import-melonds.png' % (100 * same)


MELON_LOAD = [['wait', 600]] + [['press', 'START'], ['wait', 300]] * 4 + [['wait', 300], ['press', 'DOWN', 10],
              ['wait', 60], ['press', 'A', 10], ['wait', 150], ['touch', 220, 117, 15], ['wait', 600],
              ['press', 'B', 6], ['wait', 60]]


def p_pets_gate():
    """Phase 9 gate, in melonDS with real taps (what Jonathan plays on), in two sessions:
    1. at the Farmer's Market (a save with the Puppy and treats on the Bayou Bazaar's shelf): open the shop,
       buy both, save (Options > Save Game);
    (DeSmuME takes that save home: the one step not done with taps, the trip across the city)
    2. at home: Pockets, place the Puppy; walk up, A, Pet; A, Feed (uses the treats); save.
    That last save, loaded in DeSmuME after a power-off: the Puppy is at home (critter kind 7), remembered by
    pets-kit with its needs, the treats are gone and $70 was paid (build/proofs/pets-gate-*.png)."""
    sys.path.insert(0, os.path.join(KIT, 'verify'))
    import urbz_melon as M
    if not M.available():
        return False, 'melonDS not set up: run verify/melonds_setup.sh (Linux), then rerun this proof'
    rom = build('pets-menu', [os.path.join(KIT, 'mods', 'pets')])[0]
    work = tempfile.mkdtemp(prefix='urbz-proof-')
    load = json.load(open(os.path.join(KIT, 'verify', 'scripts', 'loadgame.json'))) + [['press', 'B', 6], ['wait', 60]]
    save = json.load(open(os.path.join(KIT, 'verify', 'scripts', 'savegame.json')))
    # the shelf: a save at the clerk with the Puppy and treats in today's stock (stock is saved with the game)
    p = os.path.join(work, 'stock.json')
    json.dump(load + [['poke', '0x%08X=%s' % (SHOP_9, (struct.pack('<HI', 386, 0) + struct.pack('<HI', 396, 0)).hex())],
                      ['wait', 20]] + save, open(p, 'w'))
    stocked = os.path.join(work, 'stocked.sav')
    run(VERIFY + ['play', rom, '--sav', os.path.join(KIT, 'verify', 'saves', 'pet-shop.sav'), '--script', p,
                  '--save', os.path.join(work, 'a.dst'), '--export-sav', stocked])
    # 1. melonDS: buy and save
    shop = [x for x in _shop_script([386, 396]) if x[0] != 'poke']
    shop = MELON_LOAD + shop[len(load):] + [['touch', 236, 75, 6], ['wait', 120]] + save   # leave the shop
    out1 = os.path.join(work, 'melon1')
    shots1 = dict(M.run(rom, shop, sav=stocked, out=out1))
    bought = os.path.join(out1, 'game.sav')
    # DeSmuME: the trip home, then save
    p = os.path.join(work, 'home.json')
    json.dump(load + _area_goto(22) + [['wait', 60]] + save, open(p, 'w'))
    home = os.path.join(work, 'home.sav')
    run(VERIFY + ['play', rom, '--sav', bought, '--script', p, '--save', os.path.join(work, 'b.dst'), '--export-sav', home])
    # 2. melonDS: place, pet, feed, save
    place = [["touch", 236, 166, 8], ["wait", 90], ["touch", 84, 75, 8], ["wait", 90], ["touch", 131, 36, 8],
             ["wait", 30], ["touch", 131, 36, 8], ["wait", 90], ["touch", 236, 166, 8], ["wait", 60]] + \
        [["press", "DOWN", 12], ["wait", 20]] * 3 + [["press", "A", 6], ["wait", 20]]
    talk = [['press', 'A', 4], ['wait', 40], ['shot', 'menu'], ['press', 'A', 4], ['wait', 150], ['shot', 'petting'],
            ['wait', 300], ['press', 'A', 4], ['wait', 40], ['press', 'DOWN', 4], ['wait', 10], ['press', 'DOWN', 4],
            ['wait', 10], ['press', 'A', 4], ['wait', 120], ['shot', 'feeding'], ['wait', 300]]
    out2 = os.path.join(work, 'melon2')
    shots2 = dict(M.run(rom, MELON_LOAD + place + talk + save, sav=home, out=out2))
    for n, f in list(shots1.items()) + list(shots2.items()):
        if n in ('bought', 'menu', 'petting', 'feeding'):
            shutil.copy(f, os.path.join(OUT, 'pets-gate-%s.png' % n))
    for n, f in shots2.items():
        if n in ('save-slot', 'overwrite', 'saved'):
            shutil.copy(f, os.path.join(OUT, 'pets-gate-2-%s.png' % n))
    # DeSmuME: power on, load what melonDS saved
    p = os.path.join(work, 'check.json')
    json.dump(load + [['wait', 240]], open(p, 'w'))
    out = run(VERIFY + ['ram', rom, '--sav', os.path.join(out2, 'game.sav'), '--script', p, '--frames', '30',
                        '--read', HEAP_SCAN, '--read', '0x02141338:1', '--read', '0x0214188C:12', '--read', '0x02141124:4'])
    vals = {l.split(' = ')[0].strip(): bytes.fromhex(l.split(' = ')[1].strip()) for l in out.splitlines() if ' = ' in l}
    st = _pets_stats(vals[HEAP_SCAN])
    kinds = sorted(k for _, k in critters(vals[HEAP_SCAN]) if k >= 7)
    n = vals['0x02141338:1'][0]
    items = [struct.unpack_from('<H', vals['0x0214188C:12'], 6 * k)[0] for k in range(min(n, 2))]
    money = struct.unpack('<i', vals['0x02141124:4'])[0]
    hunger, happy = st['mood0'] & 0xFF, (st['mood0'] >> 8) & 0xFF
    ok = kinds == [7] and st['loaded'] == 1 and 386 not in items and 396 not in items and money == 850 - 70 and \
        hunger >= 95 and happy > 80
    return ok, 'after melonDS (buy, save) + DeSmuME (the trip home) + melonDS (place, Pet, Feed, save), loaded in ' \
        'DeSmuME: pet critters %s, my pets %d (hunger %d, happiness %d), Pockets %s, money $%d; ' \
        'build/proofs/pets-gate-*.png' % (kinds, st['loaded'], hunger, happy, items, money)


# ---- Phase 10: beds, moving home, the Pets page, the strays quest (docs/dev/plan-phase10.md) ----------------------
LOAD_SCRIPT = os.path.join(KIT, 'verify', 'scripts', 'loadgame.json')


def _load():
    return json.load(open(LOAD_SCRIPT)) + [['press', 'B', 6], ['wait', 60]]


def _ram_run(rom, sav, script, *reads):
    """{read: bytes} and the evidence folder, after a script from a save (DeSmuME)."""
    p = os.path.join(tempfile.mkdtemp(prefix='urbz-proof-'), 's.json')
    json.dump(script, open(p, 'w'))
    cmd = VERIFY + ['ram', rom, '--sav', sav, '--script', p, '--frames', '1']
    for r in (HEAP_SCAN,) + reads:
        cmd += ['--read', r]
    out = run(cmd)
    vals = {l.split(' = ')[0].strip(): bytes.fromhex(l.split(' = ')[1].strip()) for l in out.splitlines() if ' = ' in l}
    return vals, out.strip().splitlines()[-1].split('evidence: ')[-1]


def _shot(ev, name, out_name):
    f = glob.glob(os.path.join(ev, '*_%s.png' % name))
    if f:
        shutil.copy(f[0], os.path.join(OUT, out_name))


WORLD = '0x02100000:0x100000'                 # the entity pool and more, to walk the world's entity list


def _world(mem):
    """[(address, type, id, x, y)] of the world's entities (entity_lists context 0) in a WORLD dump."""
    rd = lambda a, n: mem[a - 0x02100000:a - 0x02100000 + n]
    e, out = struct.unpack('<I', rd(0x02121AF0, 4))[0], []
    while e and 0x02100000 <= e < 0x02200000 and len(out) < 400:
        t, k = struct.unpack('<HH', rd(e + 8, 4))
        x, y = struct.unpack('<ii', rd(e + 0x18, 8))
        out.append((e, t, k, x >> 16, y >> 16))
        e = struct.unpack('<I', rd(e, 4))[0]
    return out


def p_pets_beds():
    """Beds (Phase 10): Dog Basket, Cat Bed, Rabbit Hutch, Small Pet House, Bird Cage (imported from Apartment
    Pets, objects 397-401). At night a pet walks to its own bed and sleeps in the middle of it (bed_spot
    [30, 4]), drawn over it (pets get the game's draw-sort callback, 2026-10-07). From the apartment save at
    23:30: a Dog Basket and two Puppies: one sleeps in the basket, the other (no second basket) on the floor;
    the Kitten and its Cat Bed the same (build/proofs/pets-beds-*.png)."""
    import urbz_pets as PT
    rom = build('pets-beds', [os.path.join(KIT, 'mods', 'pets')])[0]
    work = tempfile.mkdtemp(prefix='urbz-proof-')
    night = os.path.join(work, 'night.sav')
    run([sys.executable, os.path.join(KIT, 'kit', 'urbz_save.py'), 'set', os.path.join(KIT, 'verify', 'saves', 'apartment.sav'),
         night, '--clock', '23:30'])
    res = []
    for pet, bed, second in ((386, 397, True), (389, 398, False)):
        script = _load() + _pocket_place(bed, ['RIGHT'] * 2) + _pocket_place(pet, ['DOWN'] * 3)
        if second:
            script += _pocket_place(pet, ['DOWN'] * 2)
        script += [['wait', 900], ['shot', 'bed']]
        vals, ev = _ram_run(rom, night, script)
        st = _pets_stats(vals[HEAP_SCAN])
        _shot(ev, 'bed', 'pets-beds-%d.png' % pet)
        bx, by, px, py = st['bed0'] & 0xFFFF, st['bed0'] >> 16, st['pet0'] & 0xFFFF, st['pet0'] >> 16
        action = PET_ACTIONS[st['mood0'] >> 24] if st['mood0'] >> 24 < len(PET_ACTIONS) else '?'
        res.append((pet, st['n'], st['to_bed'], st['in_bed'], (px - bx, py - by), action))
    ok = all(n >= 1 and to >= 1 and inb == 1 and off == tuple(PT.DEFAULT_BED_SPOT) and a == 'bedsleep' for _, n, to, inb, off, a in res) \
        and res[0][1] == 2
    return ok, '; '.join('%d: my pets %d, went to bed %d, in bed %d, at the bed %+d %+d, %s' % (
        pet, n, to, inb, off[0], off[1], a) for pet, n, to, inb, off, a in res) + '; build/proofs/pets-beds-*.png'


def p_pets_move():
    """Moving house (Phase 10): from the apartment save (the Small Brownstone, area 22) with the Puppy let loose
    at home, rent the Large Brownstone at its sign in Urbania Park (lot 2). Going home now means area 23:
    the Puppy is there (pets-kit moved it), not in 22; and after save + power-off + load too."""
    rom = build('pets-move', [os.path.join(KIT, 'mods', 'pets')])[0]
    work = tempfile.mkdtemp(prefix='urbz-proof-')
    rent = [['wait', 60], ['press', 'DOWN', 20], ['wait', 10], ['press', 'A', 6], ['wait', 90], ['shot', 'sign'],
            ['press', 'A', 6], ['wait', 240], ['press', 'A', 6], ['wait', 240], ['press', 'A', 6], ['wait', 300],
            ['press', 'B', 6], ['wait', 200]]
    script = _load() + _pocket_place(386, ['DOWN'] * 3) + [['poke', '0x02141124=f4010000']] + \
        _area_goto(19, 1) + rent + _area_goto(23) + [['wait', 300], ['shot', 'new-home']]
    p = os.path.join(work, 'move.json')
    save = json.load(open(os.path.join(KIT, 'verify', 'scripts', 'savegame.json')))
    json.dump(script + save, open(p, 'w'))
    moved = os.path.join(work, 'moved.sav')
    run(VERIFY + ['play', rom, '--sav', os.path.join(KIT, 'verify', 'saves', 'apartment.sav'), '--script', p,
                  '--save', os.path.join(work, 'm.dst'), '--export-sav', moved])
    ev = sorted(glob.glob(os.path.join(KIT, 'verify', 'evidence', '*-play')))[-1]
    for n in ('sign', 'new-home'):
        _shot(ev, n, 'pets-move-%s.png' % n)
    vals, _ = _ram_run(rom, os.path.join(KIT, 'verify', 'saves', 'apartment.sav'), script + [['wait', 30]],
                       '0x02141230:1')
    st, lot = _pets_stats(vals[HEAP_SCAN]), vals['0x02141230:1'][0]
    there = sorted(k for _, k in critters(vals[HEAP_SCAN]) if k >= 7)
    vals2, _ = _ram_run(rom, moved, _load() + [['wait', 300]], '0x02141230:1')
    st2 = _pets_stats(vals2[HEAP_SCAN])
    after = sorted(k for _, k in critters(vals2[HEAP_SCAN]) if k >= 7)
    old = _ram_run(rom, moved, _load() + _area_goto(22) + [['wait', 300]])[0]
    left = sorted(k for _, k in critters(old[HEAP_SCAN]) if k >= 7)
    ok = lot == 2 and st['moved'] >= 1 and there == [7] and after == [7] and st2['loaded'] == 1 and left == []
    return ok, 'home lot %d; in the new home (23): pet critters %s (pets-kit moved %d); after save + load: %s ' \
        '(my pets %d); in the old home (22): %s; build/proofs/pets-move-*.png' % (
            lot, there, st['moved'], after, st2['loaded'], left)


def p_pets_page():
    """The Pets page (Phase 10): Options > Mods shows "Pets" (pets-kit, always on: just its page); its page lists
    my pets with what they are doing, food and fun. From the apartment save with the Puppy let loose, real
    touches (build/proofs/pets-page-*.png)."""
    rom = build('pets-page', [os.path.join(KIT, 'mods', 'pets')])[0]
    sav = os.path.join(KIT, 'verify', 'saves', 'apartment.sav')
    taps = [['wait', 200], ['touch', 128, 180, 8], ['wait', 60], ['touch', 61, 120, 8], ['wait', 60], ['shot', 'mods'],
            ['touch', 64, 28, 8], ['wait', 60], ['shot', 'info']]
    vals, ev = _ram_run(rom, sav, _load() + _pocket_place(386, ['DOWN'] * 3) + taps, '0x02144CEC:4')
    ui = struct.unpack('<I', vals['0x02144CEC:4'])[0]
    menu = _ram_run(rom, sav, _load() + _pocket_place(386, ['DOWN'] * 3) + taps, '0x%08X:12' % ui)[0]['0x%08X:12' % ui]
    st = _pets_stats(vals[HEAP_SCAN])
    for n in ('mods', 'info'):
        _shot(ev, n, 'pets-page-%s.png' % n)
    open_menu = struct.unpack_from('<I', menu, 8)[0]
    ok = open_menu == 6 and st['page_lines'] >= 1
    return ok, 'open menu after the taps: %d (6 = an info page); lines printed %d; build/proofs/pets-page-*.png' % (
        open_menu, st['page_lines'])


URBANIA = os.path.join(KIT, 'verify', 'saves', 'urbania.sav')


def _strays_script(rom):
    """Script pieces for the strays quest from urbania.sav: (arrive, near the Puppy with 2 treats, feed day 1,
    feed day 2, take home). The player is put next to the Puppy (the harness can't walk him across the park)."""
    arrive = _load() + [['wait', 1000], ['shot', 'intro'], ['press', 'A', 4], ['wait', 60]]
    vals, _ = _ram_run(rom, URBANIA, arrive, WORLD)
    ents = _world(vals[WORLD])
    player = [e for e, t, *_ in ents if t == 0][0]
    pets = [(k, x, y) for _, t, k, x, y in ents if t == 9 and k >= 7]
    px, py = [(x, y) for k, x, y in pets if k == 7][0]
    xy = struct.pack('<iiii', (px + 10) << 16, (py + 6) << 16, (px + 10) << 16, (py + 6) << 16).hex()
    near = [['poke', '0x0214188C=' + (struct.pack('<HI', 396, 0) * 2).hex()], ['poke', '0x02141338=02'],
            ['poke', '0x%08X=%s' % (player + 0x18, xy)], ['wait', 200]]
    feed1 = [['press', 'A', 4], ['wait', 120], ['shot', 'menu1'], ['press', 'A', 4], ['wait', 400], ['shot', 'fed1'],
             ['press', 'A', 4], ['wait', 100]]
    feed2 = [['poke', '0x0214112C=0500'], ['wait', 200], ['press', 'A', 4], ['wait', 120], ['shot', 'menu2'],
             ['press', 'DOWN', 4], ['wait', 10], ['press', 'A', 4], ['wait', 400], ['shot', 'fed2'], ['press', 'A', 4],
             ['wait', 100]]
    take = [['wait', 150], ['press', 'A', 4], ['wait', 120], ['shot', 'menu3'], ['press', 'DOWN', 4], ['wait', 10],
            ['press', 'DOWN', 4], ['wait', 10], ['press', 'A', 4], ['wait', 160], ['shot', 'took'], ['press', 'A', 4],
            ['wait', 500], ['shot', 'adopted'], ['press', 'A', 4], ['wait', 300], ['shot', 'follows']]
    return arrive, near, feed1, feed2, take, pets


def p_strays_appear():
    """The strays (Phase 10): out of jail (urbania.sav: goal m0g5 "Find a Place to Live" active) a stray Puppy
    and a stray Kitten are in Urbania Park and a box says so; not in the lobby save (still in the tower)."""
    rom = build('strays', [os.path.join(KIT, 'mods', 'pets')])[0]
    arrive, _, _, _, _, pets = _strays_script(rom)
    vals, ev = _ram_run(rom, URBANIA, arrive)
    st = _pets_stats(vals[HEAP_SCAN])
    _shot(ev, 'intro', 'strays-intro.png')
    lob = _ram_run(rom, os.path.join(KIT, 'verify', 'saves', 'lobby.sav'), _load() + _area_goto(19) + [['wait', 300]])[0]
    lob_pets = sorted(k for _, k in critters(lob[HEAP_SCAN]) if k >= 7)
    ok = sorted(k for k, _, _ in pets) == [7, 8] and st['quest'] == 1 and st['msgs'] >= 1 and lob_pets == []
    return ok, 'out of jail, Urbania Park: strays %s, intro box %d; before (lobby save, then the park): %s; ' \
        'build/proofs/strays-intro.png' % (sorted(pets), st['msgs'], lob_pets)


def p_strays_trust():
    """The strays quest (Phase 10): next to the stray Puppy with two Pet Treats: A, Feed (trust 1: "Come back
    tomorrow"); the next day A, Feed (trust 2: "trusts you"); A, Take Home: the Puppy is in Pockets, a
    townsperson walks over and adopts the Kitten ("... adopted the stray Kitten"), which then follows them.
    Saved and loaded half-way, the trust is kept (build/proofs/strays-*.png)."""
    rom = build('strays', [os.path.join(KIT, 'mods', 'pets')])[0]
    arrive, near, feed1, feed2, take, _ = _strays_script(rom)
    save = json.load(open(os.path.join(KIT, 'verify', 'scripts', 'savegame.json')))
    vals, ev = _ram_run(rom, URBANIA, arrive + near + feed1 + feed2 + take, '0x02141338:1', '0x0214188C:12', WORLD)
    st = _pets_stats(vals[HEAP_SCAN])
    for n in ('menu1', 'fed1', 'menu2', 'fed2', 'menu3', 'took', 'adopted', 'follows'):
        _shot(ev, n, 'strays-%s.png' % n)
    n = vals['0x02141338:1'][0]
    pockets = [struct.unpack_from('<H', vals['0x0214188C:12'], 6 * k)[0] for k in range(min(n, 2))]
    kitten = [(x, y) for _, t, k, x, y in _world(vals[WORLD]) if t == 9 and k == 8]
    adopter = [(x, y) for _, t, k, x, y in _world(vals[WORLD]) if t == 7 and k == st['adopter']]
    near_owner = bool(kitten and adopter and (kitten[0][0] - adopter[0][0]) ** 2 + (kitten[0][1] - adopter[0][1]) ** 2 < 60 * 60)
    # half-way: fed once, saved, loaded
    work = tempfile.mkdtemp(prefix='urbz-proof-')
    p = os.path.join(work, 'half.json')
    json.dump(arrive + near + feed1 + save, open(p, 'w'))
    half = os.path.join(work, 'half.sav')
    run(VERIFY + ['play', rom, '--sav', URBANIA, '--script', p, '--save', os.path.join(work, 'h.dst'), '--export-sav', half])
    st2 = _pets_stats(_ram_run(rom, half, _load() + [['wait', 300]])[0][HEAP_SCAN])
    trust = st['trust']
    ok = st['stray_fed'] == 2 and st['quest'] == 2 and 386 in pockets and 396 not in pockets and \
        trust & 0xFF == 2 and (trust >> 24) & 1 and 31 <= st['adopter'] < 80 and near_owner and st2['trust'] & 0xFF == 1
    return ok, 'fed %d time(s), Puppy trust %d, taken: Pockets %s; Kitten adopted by person %d (walked over: %d), ' \
        'next to them: %s; saved after the first feed and loaded: Puppy trust %d; build/proofs/strays-*.png' % (
            st['stray_fed'], trust & 0xFF, pockets, st['adopter'], st['adopt_walk'], near_owner, st2['trust'] & 0xFF)


def p_pets_stall():
    """Early pet things (Phase 10): the gift stall in Urbania Park (clerk 24 by the Small Brownstone, shop list 18:
    flowers, chocolates, comics) also sells Pet Treats, the Dog Basket and the Cat Bed, so a new player can feed
    the strays and look after the one they adopt. (The Second Looks Thrift Emporium next door is an auction.)
    From urbania.sav ($200): its shelf stocked with treats and a basket, step up to the clerk and press A (the
    shop opens), buy both: $45 paid, both in Pockets (build/proofs/pets-stall.png)."""
    rom = build('pets-stall', [os.path.join(KIT, 'mods', 'pets')])[0]
    start = _load() + [['wait', 1000], ['press', 'A', 4], ['wait', 60]]       # the strays' intro box first
    vals, _ = _ram_run(rom, URBANIA, start, WORLD, '0x02141310:8')
    ents = _world(vals[WORLD])
    player = [e for e, t, *_ in ents if t == 0][0]
    clerk = [(x, y) for _, t, k, x, y in ents if t == 7 and k == 24]
    count, cap, _, slots = struct.unpack('<BBHI', vals['0x02141310:8'])
    if not clerk:
        return False, 'no clerk (person 24) in Urbania Park'
    cx, cy = clerk[0]
    xy = struct.pack('<iiii', cx << 16, (cy + 30) << 16, cx << 16, (cy + 30) << 16).hex()
    stock = struct.pack('<HIHI', 396, 0, 397, 0)
    s = start + [['poke', '0x%08X=%s' % (slots, stock.hex())], ['poke', '0x02141310=02'],
                 ['poke', '0x%08X=%s' % (player + 0x18, xy)], ['wait', 30]]
    s += [['press', 'UP', 4], ['press', 'A', 4], ['wait', 20]] * 8 + [['wait', 30], ['shot', 'shop']]
    s += [['touch', 147, 58, 4], ['wait', 4], ['touch', 147, 58, 4], ['wait', 60]] * 2 + [['shot', 'bought']]
    vals, ev = _ram_run(rom, URBANIA, s, '0x02141338:1', '0x0214188C:12', '0x02141124:4')
    _shot(ev, 'bought', 'pets-stall.png')
    n = vals['0x02141338:1'][0]
    items = [struct.unpack_from('<H', vals['0x0214188C:12'], 6 * k)[0] for k in range(min(n, 2))]
    money = struct.unpack('<i', vals['0x02141124:4'])[0]
    ok = sorted(items) == [396, 397] and money == 200 - 45
    return ok, 'shelf (list 18) had %d of %d; clerk at %s; Pockets: %s, money $%d (was $200); ' \
        'build/proofs/pets-stall.png' % (count, cap, clerk[0], items, money)

def _player_poke(rom, sav, script, where):
    """A poke that puts the player at where(world entities) -> (x, y), found by running script from sav."""
    vals, _ = _ram_run(rom, sav, script, WORLD)
    ents = _world(vals[WORLD])
    player = [e for e, t, *_ in ents if t == 0][0]
    x, y = where(ents)
    return ['poke', '0x%08X=%s' % (player + 0x18, struct.pack('<iiii', x << 16, y << 16, x << 16, y << 16).hex())]


# ---- the pets test-play fixes (2026-10-09) ----------------------------------------------------------------
APARTMENT = os.path.join(KIT, 'verify', 'saves', 'apartment.sav')
# Walks that put the four beds and the eight pets on free spots of the Small Brownstone, one after another
# (found by trying, verify-pets-session 2026-10-09; a pet that wandered onto a spot can make one fail).
MANY_PLACES = [(397, ['DOWN'] * 2), (398, ['RIGHT'] * 3 + ['UP'] * 2), (399, ['UP'] * 2), (400, ['UP'] * 3 + ['RIGHT'] * 3),
               (386, ['RIGHT'] * 4), (389, ['DOWN'] * 4), (390, ['DOWN'] * 2), (391, ['DOWN'] * 3 + ['RIGHT'] * 2),
               (392, ['RIGHT'] * 4), (393, ['DOWN'] * 3 + ['RIGHT'] * 2), (394, ['DOWN'] * 4), (395, ['DOWN'] * 3 + ['RIGHT'] * 2)]
PET_GROUPS = {7: 'pets1', 9: 'pets1', 12: 'pets1', 8: 'pets2', 13: 'pets2', 10: 'pets3', 11: 'pets3', 14: 'pets3'}


def _rested(script):
    return [['poke', '0x02141204=' + '00000060' * 8]] + script


def p_pets_colours():
    """Colours for everyone (2026-10-09): the DS has 7 sprite colour rows free at home and each pet and bed took
    one, so with 4 beds and 3 pets out the others were drawn in the Bunny's black and white. Pets of one
    pets.json "palette" group, and the beds (objects.json "beds"), now share one palette file and so one row.
    From the apartment save, the 4 beds and the 8 pets put down: rows per group; Options > Mods > Pets, R x4
    scrolls the page, which lists all 8 (build/proofs/pets-colours.png, pets-page-scroll.png)."""
    rom = build('pets-play', [os.path.join(KIT, 'mods', 'pets')])[0]
    script = _load()
    for obj, steps in MANY_PLACES:
        script += _rested(_pocket_place(obj, steps))
    script += [['wait', 120], ['shot', 'many']]
    taps = [['touch', 128, 180, 8], ['wait', 60], ['touch', 61, 120, 8], ['wait', 60], ['touch', 64, 28, 8], ['wait', 60],
            ['shot', 'page0']] + [['press', 'R', 4], ['wait', 30]] * 4 + [['shot', 'page4']]
    vals, ev = _ram_run(rom, APARTMENT, script + taps, WORLD)
    _shot(ev, 'many', 'pets-colours.png')
    _shot(ev, 'page4', 'pets-page-scroll.png')
    mem = vals[WORLD]
    rows = {}
    for e, t, k, x, y in _world(mem):
        if (t == 9 and k in PET_GROUPS) or (t == 5 and 397 <= k <= 401):
            w = struct.unpack_from('<I', mem, e + 0x90 - 0x02100000)[0]
            rows.setdefault(PET_GROUPS.get(k, 'beds') if t == 9 else 'beds', set()).add((w >> 12) & 15)
    st = _pets_stats(vals[HEAP_SCAN])
    one_each = all(len(r) == 1 for r in rows.values())
    used = sorted(set().union(*rows.values())) if rows else []
    ok = st['n'] >= 6 and one_each and len(used) == len(rows) and 15 not in used and st['page_lines'] >= 9
    return ok, 'pets out %d; colour rows: %s (one per group, none sharing: %s); Pets page lines printed %d; ' \
        'build/proofs/pets-colours.png, pets-page-scroll.png' % (
            st['n'], ', '.join('%s %s' % (g, sorted(r)) for g, r in sorted(rows.items())), one_each and len(used) == len(rows),
            st['page_lines'])


def p_pets_night():
    """A night's sleep (2026-10-09): a pet whose bed it couldn't reach tried again every 5 s and started its sleep
    over each time, so it never woke (still asleep at 2 pm), and the others got up every half hour. Now it
    sleeps where it is until morning, nobody gets up at night, and they're up after 7. From the apartment save
    at 21:30: the four beds and the Puppy; at 02:00 and 05:00 it's asleep (and did nothing else in between), by
    09:30 up; its hunger went down by about 15 (needs drop by about 60 a day, half as fast asleep)."""
    rom = build('pets-play', [os.path.join(KIT, 'mods', 'pets')])[0]
    work = tempfile.mkdtemp(prefix='urbz-proof-')
    night = os.path.join(work, 'night.sav')
    run([sys.executable, os.path.join(KIT, 'kit', 'urbz_save.py'), 'set', APARTMENT, night, '--clock', '21:30'])
    place = _load() + sum((_rested(_pocket_place(o, st)) for o, st in MANY_PLACES[:5]), [])   # the 4 beds, the Puppy
    res = []
    for until in ('02:00', '05:00', '09:30'):
        h, m = map(int, until.split(':'))
        mins = ((h * 60 + m) - (21 * 60 + 30)) % (24 * 60) - 20
        s = place + sum(([['poke', '0x02141204=' + '00000060' * 8], ['wait', 1200]] for _ in range(mins * 40 // 1200)), [])
        vals, _ = _ram_run(rom, night, s, '0x0214112C:4')
        st = _pets_stats(vals[HEAP_SCAN])
        a = st['mood0'] >> 24
        res.append((until, PET_ACTIONS[a] if a < len(PET_ACTIONS) else a, st['mood0'] & 0xFF, st['acts']))
        if not st['n']:
            return False, 'the Puppy was not put down'
    sleep_ok = all(r[1] in ('sleep', 'bedsleep') for r in res[:2]) and res[2][1] not in ('sleep', 'bedsleep')
    quiet = res[1][3] - res[0][3] <= 2                   # no getting up between 02:00 and 05:00
    ok = sleep_ok and quiet and 80 - 25 <= res[2][2] < 80
    return ok, '; '.join('%s: %s (hunger %d, actions so far %d)' % r for r in res)


def p_pets_come_back():
    """Pets stay with you (2026-10-09): the game only runs critters near the screen, so a pet that wandered into
    the next room stood frozen there for good. Now one that strays more than 100 px while wandering walks back the
    way it came, and one out of sight is brought back. From the apartment save: the Puppy put down, then moved into
    the bedroom (where the Guinea Pig got stuck in the test-play); a few seconds later it's back by you."""
    rom = build('pets-play', [os.path.join(KIT, 'mods', 'pets')])[0]
    base = _load() + _pocket_place(386, ['DOWN'] * 2)
    vals, _ = _ram_run(rom, APARTMENT, base, WORLD)
    pup = [e for e, t, k, *_ in _world(vals[WORLD]) if t == 9 and k == 7][0]
    xy = struct.pack('<iiii', 308 << 16, 256 << 16, 308 << 16, 256 << 16).hex()
    vals, _ = _ram_run(rom, APARTMENT, base + [['poke', '0x%08X=%s' % (pup + 0x18, xy)], ['wait', 600]], WORLD)
    st = _pets_stats(vals[HEAP_SCAN])
    ents = _world(vals[WORLD])
    px, py = [(x, y) for _, t, k, x, y in ents if t == 9 and k == 7][0]
    me = [(x, y) for _, t, k, x, y in ents if t == 0][0]
    d = ((px - me[0]) ** 2 + (py - me[1]) ** 2) ** 0.5
    ok = st['brought'] >= 1 and d < 100
    return ok, 'put in the bedroom (308, 256); 10 s later at (%d, %d), %d px from you; brought back %d time(s)' % (
        px, py, d, st['brought'])


def p_pets_not_yours():
    """Only your own pets go to Pockets (Jonathan, 2026-10-09: after the strays quest he pocketed the Puppy its new
    owner, Gramma Hattie, had adopted). The game's pick-up (critter state 0x12) now gives back a pet only when
    it's one of yours. After the quest (strays-trust's steps), the adopted Kitten is put in the pick-up state:
    it stays, Pockets don't change; your own Puppy, let loose at home, the same way: back in Pockets."""
    rom = build('strays', [os.path.join(KIT, 'mods', 'pets')])[0]
    arrive, near, feed1, feed2, take, _ = _strays_script(rom)
    quest = arrive + near + feed1 + feed2 + take
    vals, _ = _ram_run(rom, URBANIA, quest, WORLD, '0x02141338:1')
    kit = [e for e, t, k, *_ in _world(vals[WORLD]) if t == 9 and k == 8][0]
    n0 = vals['0x02141338:1'][0]
    pick = lambda e: [['poke', '0x%08X=0000' % (e + 0x108)], ['poke', '0x%08X=120E' % (e + 0x104)], ['wait', 120]]
    # the case Jonathan hit: the adopted stray no longer followed by the quest (stray_live[1].e = 0), so the game's
    # own wandering and pick-up run on it
    syms = json.load(open(os.path.join(KIT, 'code', 'pets-kit', 'build', 'patch.json')))['symbols']
    heap = vals[HEAP_SCAN]
    base = 0x0214DE20 + heap.find(struct.pack('<I', 0x53544550)) - syms['pets_stats']
    loose = [['poke', '0x%08X=00000000' % (base + syms['stray_live'] + 16)], ['wait', 30]]
    vals, _ = _ram_run(rom, URBANIA, quest + loose + pick(kit), WORLD, '0x02141338:1')
    still = [e for e, t, k, *_ in _world(vals[WORLD]) if t == 9 and k == 8]
    n1 = vals['0x02141338:1'][0]
    base = _load() + _pocket_place(386, ['DOWN'] * 2)
    v2, _ = _ram_run(rom, APARTMENT, base, WORLD)
    pup = [e for e, t, k, *_ in _world(v2[WORLD]) if t == 9 and k == 7][0]
    lb = 0x0214DE20 + v2[HEAP_SCAN].find(struct.pack('<I', 0x53544550)) - syms['pets_stats'] + syms['live']
    wander = [['poke', '0x%08X=0000ff7f' % (lb + 4)]]        # live[0]: mode wander, a long wander (the game's own update)
    v3, _ = _ram_run(rom, APARTMENT, base + wander + pick(pup), WORLD, '0x02141338:1', '0x0214188C:2')
    mine_back = struct.unpack('<H', v3['0x0214188C:2'])[0] == 386 and not [1 for _, t, k, *_ in _world(v3[WORLD]) if t == 9 and k == 7]
    ok = bool(still) and n1 == n0 and mine_back
    return ok, 'adopted Kitten picked up: still there %s, Pockets %d -> %d; your own Puppy: back in Pockets %s' % (
        bool(still), n0, n1, mine_back)


def p_pets_play():
    """Play (2026-10-09): you only stood there; now you crouch and bounce (player animation 0x90) while the pet
    plays. From the apartment save, next to the Puppy: A, Play (build/proofs/pets-play.png)."""
    rom = build('pets-play', [os.path.join(KIT, 'mods', 'pets')])[0]
    base = _load() + _pocket_place(386, ['DOWN'] * 2)
    at = _player_poke(rom, APARTMENT, base, lambda es: [(x + 18, y) for _, t, k, x, y in es if t == 9 and k == 7][0])
    s = base + [at, ['press', 'LEFT', 2], ['wait', 5], ['press', 'A', 4], ['wait', 40], ['press', 'DOWN', 4], ['wait', 10],
                ['press', 'A', 4], ['wait', 80], ['shot', 'play']]
    vals, ev = _ram_run(rom, APARTMENT, s, WORLD)
    _shot(ev, 'play', 'pets-play.png')
    me = [e for e, t, *_ in _world(vals[WORLD]) if t == 0][0]
    state = vals[WORLD][me + 0x104 - 0x02100000]           # 0 while playing along (0x10 = walking about)
    st = _pets_stats(vals[HEAP_SCAN])
    return st['last_pick'] == 2 and state == 0, 'picked %d (2 = Play), your state while playing %#x; ' \
        'build/proofs/pets-play.png' % (st['last_pick'], state)


def p_pets_gate2():
    """Phase 10 gate, in melonDS with real taps (what Jonathan plays on), five sessions; DeSmuME only takes the
    saves across the park and the days in between (the trips the harness can't walk):
    1. at Drifter Woods' stall in Urbania Park (shelf: Pet Treats x2 and a Dog Basket): open the shop, buy all three;
    2. by the stray Puppy: stand still (it comes up), A, Feed, OK;
    3. the next day: A, Feed, OK ("trusts you");
    4. A, Take Home, OK; a townsperson adopts the Kitten, OK;
    5. at home (the Small Brownstone, rented in DeSmuME), at night: place the basket, then the Puppy: it goes to
       its basket and sleeps; Options > Mods > Pets shows it.
    Saved after each; the last save, loaded in DeSmuME: the Puppy is home and in its basket, the quest is
    done (the Kitten went with its new owner) (build/proofs/pets-gate2-*.png)."""
    sys.path.insert(0, os.path.join(KIT, 'verify'))
    import urbz_melon as M
    if not M.available():
        return False, 'melonDS not set up: run verify/melonds_setup.sh (Linux), then rerun this proof'
    rom = build('pets-gate2', [os.path.join(KIT, 'mods', 'pets')])[0]
    work = tempfile.mkdtemp(prefix='urbz-proof-')
    load = _load()
    save = json.load(open(os.path.join(KIT, 'verify', 'scripts', 'savegame.json')))
    shots = {}

    rested = ['poke', '0x02141204=' + '00000060' * 8]    # needs topped up: a long test day ends in hospital

    def desmume(sav, script, name):
        p = os.path.join(work, name + '.json')
        json.dump(script[:len(load)] + [rested] + script[len(load):] + save, open(p, 'w'))
        out = os.path.join(work, name + '.sav')
        run(VERIFY + ['play', rom, '--sav', sav, '--script', p, '--save', os.path.join(work, name + '.dst'),
                      '--export-sav', out])
        return out

    def melon(sav, script, name):
        try:
            res = dict(M.run(rom, MELON_LOAD + script + save, sav=sav, out=os.path.join(work, 'melon-' + name)))
        except RuntimeError:                       # melonDS now and then fails to start: once more
            res = dict(M.run(rom, MELON_LOAD + script + save, sav=sav, out=os.path.join(work, 'melon-' + name)))
        for n, f in res.items():
            shots['%s-%s' % (name, n)] = f
        return os.path.join(work, 'melon-' + name, 'game.sav')

    # 0. DeSmuME: out of jail in the park, the strays' box answered, $300, the stall stocked, at the clerk
    intro = load + [['wait', 1000], ['press', 'A', 4], ['wait', 60]]
    vals, _ = _ram_run(rom, URBANIA, intro, '0x02141310:8')
    slots = struct.unpack('<BBHI', vals['0x02141310:8'])[3]
    stall = intro + [['poke', '0x%08X=%s' % (slots, struct.pack('<HIHIHI', 396, 0, 396, 0, 397, 0).hex())],
                     ['poke', '0x02141310=03'], ['poke', '0x02141124=2c010000']]
    at = _player_poke(rom, URBANIA, stall, lambda es: [(x, y + 30) for _, t, k, x, y in es if t == 7 and k == 24][0])
    s0 = desmume(URBANIA, stall + [at, ['wait', 60]], 'stall')
    # 1. melonDS: buy 2 treats and the basket
    buy = [['press', 'UP', 4], ['press', 'A', 4], ['wait', 20]] * 8 + [['wait', 30], ['shot', 'shop']]
    buy += [['touch', 147, 58, 4], ['wait', 4], ['touch', 147, 58, 4], ['wait', 60]] * 3 + [['shot', 'bought'],
            ['touch', 236, 75, 6], ['wait', 120]]
    s1 = melon(s0, buy, 'buy')
    # DeSmuME: across the park, next to the Puppy
    near = _player_poke(rom, s1, load + [['wait', 100]],
                        lambda es: [(x + 18, y) for _, t, k, x, y in es if t == 9 and k == 7][0])
    s1b = desmume(s1, load + [near, ['wait', 60]], 'near')
    # 2. melonDS: stand still, A, Feed, OK
    close = [['press', 'B', 4], ['wait', 100], ['press', 'B', 4], ['wait', 100]]   # a box (B = cancel; harmless)
    face = [['press', 'LEFT', 2]]       # towards the Puppy (put 18 px left of you): A goes to the pet you face
    s2 = melon(s1b, face + [['wait', 300], ['press', 'A', 4], ['wait', 120], ['shot', 'menu1'], ['press', 'A', 4],
                     ['wait', 700], ['shot', 'fed1']] + close, 'day1')
    # DeSmuME: the next day, next to the Puppy again
    near = _player_poke(rom, s2, load + [['wait', 100]],
                        lambda es: [(x + 18, y) for _, t, k, x, y in es if t == 9 and k == 7][0])
    s2b = desmume(s2, load + [['poke', '0x0214112C=0900'], near, ['wait', 60]], 'nextday')
    # 3. melonDS: Feed (trust)
    s3a = melon(s2b, face + [['wait', 300], ['press', 'A', 4], ['wait', 120], ['press', 'DOWN', 4], ['wait', 10],
                      ['press', 'A', 4], ['wait', 700], ['shot', 'trusts']] + close, 'day2')
    # DeSmuME: next to the Puppy again (a townsperson close by gets your A instead: the game talks first)
    near = _player_poke(rom, s3a, load + [['wait', 100]],
                        lambda es: [(x + 18, y) for _, t, k, x, y in es if t == 9 and k == 7][0])
    s3b = desmume(s3a, load + [near, ['wait', 60]], 'again')
    # 4. melonDS: Take Home; the Kitten's new owner
    s3 = melon(s3b, face + [['wait', 300], ['press', 'A', 4], ['wait', 120], ['shot', 'menu3'], ['press', 'DOWN', 4],
                     ['wait', 10], ['press', 'DOWN', 4], ['wait', 10], ['press', 'A', 4], ['wait', 300],
                     ['shot', 'adopted'], ['press', 'B', 4], ['wait', 700], ['shot', 'kitten']] + close +
               [['wait', 200]], 'take')
    # DeSmuME: rent the Small Brownstone at its sign, go home; 23:00
    rent = [['wait', 60], ['press', 'DOWN', 20], ['wait', 10], ['press', 'A', 6], ['wait', 90], ['press', 'A', 6],
            ['wait', 240], ['press', 'A', 6], ['wait', 240], ['press', 'A', 6], ['wait', 300], ['press', 'B', 6],
            ['wait', 200]]
    s3b = desmume(s3, load + [['wait', 900]] + _area_goto(19, 0) + rent + _area_goto(22) + [['wait', 200]], 'home')
    night = os.path.join(work, 'night.sav')
    run([sys.executable, os.path.join(KIT, 'kit', 'urbz_save.py'), 'set', s3b, night, '--clock', '23:00'])
    # 4. melonDS: place the basket, then the Puppy; it sleeps in its basket; the Pets page
    place = lambda steps: [["touch", 236, 166, 8], ["wait", 90], ["touch", 84, 75, 8], ["wait", 90],
                           ["touch", 131, 36, 8], ["wait", 30], ["touch", 131, 36, 8], ["wait", 90],
                           ["touch", 236, 166, 8], ["wait", 60]] + sum(([["press", k, 12], ["wait", 20]] for k in steps), []) + \
        [["press", "A", 6], ["wait", 200]]
    s4 = melon(night, place(['RIGHT'] * 2) + place(['DOWN'] * 3) + [['wait', 1200], ['shot', 'in-bed'],
               ['touch', 128, 180, 8], ['wait', 60], ['touch', 61, 120, 8], ['wait', 60], ['touch', 64, 28, 8],
               ['wait', 60], ['shot', 'page'], ['touch', 226, 120, 8], ['wait', 60], ['touch', 128, 180, 8],
               ['wait', 60]], 'home')
    for n, f in shots.items():
        if n.split('-', 1)[1] in ('bought', 'menu1', 'fed1', 'trusts', 'menu3', 'adopted', 'kitten', 'in-bed', 'page'):
            shutil.copy(f, os.path.join(OUT, 'pets-gate2-%s.png' % n))
    # DeSmuME: power on, load what melonDS saved last
    vals, _ = _ram_run(rom, s4, load + [['wait', 900]], '0x02141338:1', '0x02141230:1', '0x02141124:4')
    st = _pets_stats(vals[HEAP_SCAN])
    kinds = sorted(k for _, k in critters(vals[HEAP_SCAN]) if k >= 7)
    trust = st['trust']
    ok = kinds == [7] and st['loaded'] == 1 and st['in_bed'] >= 1 and vals['0x02141230:1'][0] == 1 and \
        trust & 0xFF == 2 and (trust >> 24) & 1 and vals['0x02141338:1'][0] == 0
    return ok, 'after 5 melonDS sessions, loaded in DeSmuME: home lot %d, pet critters %s (my pets %d), in its ' \
        'basket %d, Puppy trust %d, Kitten gone: %d, Pockets %d item(s), money $%d; build/proofs/pets-gate2-*.png' % (
            vals['0x02141230:1'][0], kinds, st['loaded'], st['in_bed'], trust & 0xFF, (trust >> 24) & 1,
            vals['0x02141338:1'][0], struct.unpack('<i', vals['0x02141124:4'])[0])


def p_npc_seat_turns():
    """NPC Life, sitting (reported: Sue and Dusty sat down and never got up). Two places, 10 s snapshots:
    - Café Z-Bach (42) from verify/saves/cafe.sav (day 1, 12:20): Sue's visit switches between socialising
      and eating every few minutes; each switch used to stand her up and send her straight back, so she sat
      the whole visit. A use that still serves the new routine now carries on.
    - Slice O' Life Pizza (51) from verify/saves/pizza.sav (day 0, 12:30): Dusty, Cannonball and Phoebe use
      the table's chairs. Up again, people stood trapped between chair and table for a game hour (the game's
      random walks start blocked there); they now walk back where they came from, and others get the chair.
    Every sit lasts at most 60 s, and everyone who got up was more than 20 px from the seat 20 s later."""
    sys.path.insert(0, os.path.join(KIT, 'verify'))
    import urbz_verify as V
    rom = npc_life_rom('npc-seat-turns')
    report, ok = [], True
    for save, area, steps in (('cafe', 42, 26), ('pizza', 51, 40)):
        out = tempfile.mkdtemp(prefix='urbz-proof-')
        script = [['wait', 500], ['press', 'B', 4], ['wait', 300], ['press', 'B', 4], ['wait', 60]] + \
            _area_goto(area) + [['wait', 120]] + sum(([['wait', 300], ['shot', 's%02d' % k]] for k in range(steps)), [])
        job = {'rom': os.path.abspath(rom), 'out': out, 'tag': 'snap', 'script': script, 'poke': [],
               'state': V.city_state(os.path.abspath(rom), None, save), 'snap': ['0x02100000:0x100000']}
        res = V.run_child(job, timeout=3000)
        track = {}                                  # who -> [(state, x, y) or None] per snapshot
        for n, (_, files) in enumerate(res['snaps']):
            mem = open(files[0], 'rb').read()
            rd = lambda a, k: mem[a - 0x02100000:a - 0x02100000 + k]
            e = struct.unpack('<I', rd(0x02121AF0, 4))[0]
            while e and 0x02100000 <= e < 0x02200000:
                t, who = struct.unpack('<HH', rd(e + 8, 4))
                if t == 7 and 31 <= who < 80:
                    x, y = struct.unpack('<ii', rd(e + 0x18, 8))
                    track.setdefault(who, [None] * steps)[n] = (rd(e + 0x104, 1)[0], x >> 16, y >> 16)
                e = struct.unpack('<I', rd(e, 4))[0]
        sits, longest, stuck, seats = 0, 0, [], {}
        for who, seq in track.items():
            n = 0
            while n < steps:
                if seq[n] and seq[n][0] == 0x11:
                    m = n
                    while m < steps and seq[m] and seq[m][0] == 0x11:
                        m += 1
                    sits += 1
                    longest = max(longest, m - n)
                    seat = seq[m - 1][1:]
                    seats.setdefault(seat, set()).add(who)
                    later = [p for p in seq[m:m + 3] if p]
                    if m < steps - 2 and later and all(abs(p[1] - seat[0]) + abs(p[2] - seat[1]) <= 20 for p in later):
                        stuck.append(who)
                    n = m
                else:
                    n += 1
        shared = max((len(v) for v in seats.values()), default=0)
        good = sits >= 2 and longest <= 6 and not stuck
        ok = ok and good
        report.append('%s: %d sits, longest %d snapshots (at most 6), still at the seat 20 s after getting up: %s, '
                      'most people on one seat: %d' % (save, sits, longest, stuck or 'nobody', shared))
        shutil.copy(os.path.join(out, 'snap_s05.png'), os.path.join(OUT, 'npc-seat-turns-%s.png' % save))
    return ok, '; '.join(report) + '; build/proofs/npc-seat-turns-*.png'


def _npc_snaps(rom, save, area, steps, every, clock=None, player_at=None):
    """Snapshots of RAM (WORLD) every `every` frames in an area (NPC Life tests)."""
    sys.path.insert(0, os.path.join(KIT, 'verify'))
    import urbz_verify as V
    out = tempfile.mkdtemp(prefix='urbz-proof-')
    script = [['wait', 500], ['press', 'B', 4], ['wait', 300], ['press', 'B', 4], ['wait', 60]]
    if clock:
        script += [['poke', '0x0214112E=%02x%02x' % clock], ['wait', 30]]
    if area is not None:
        script += _area_goto(area) + [['wait', 120]]
    script += sum(([['wait', every], ['shot', 's%02d' % k]] for k in range(steps)), [])
    job = {'rom': os.path.abspath(rom), 'out': out, 'tag': 'snap', 'script': script, 'poke': [],
           'state': V.city_state(os.path.abspath(rom), None, save), 'snap': [WORLD]}
    res = V.run_child(job, timeout=3000)
    return [open(files[0], 'rb').read() for _, files in res['snaps'][-steps:]], out


def _npc_people(mem):
    rd = lambda a, k: mem[a - 0x02100000:a - 0x02100000 + k]
    out, e = [], struct.unpack('<I', rd(0x02121AF0, 4))[0]
    while e and 0x02100000 <= e < 0x02200000 and len(out) < 200:
        t, who = struct.unpack('<HH', rd(e + 8, 4))
        if t == 7 and 31 <= who < 80:
            x, y = struct.unpack('<ii', rd(e + 0x18, 8))
            out.append((e, who, rd(e + 0x104, 1)[0], rd(e + 0x105, 1)[0], x >> 16, y >> 16))
        e = struct.unpack('<I', rd(e, 4))[0]
    return out


def p_npc_testplay():
    """NPC Life test-play fixes (2026-10-12; Claude watched ~30 game hours, Jonathan chose the fixes):
    - Café Z-Bach (cafe.sav): its two invisible love seats put their sitter on one spot, so two people sat on
      one armchair, drawn on top of each other. Now one of ours per object, sit spots are learned, and someone
      who sits down on someone gets up again: never two people using things on one spot.
    - After a use people walked back to where they came from and then stood frozen 10-20 game minutes: now
      they carry on when they're there or stop moving. Nobody held by NPC Life without an actor for 3+
      snapshots in a row (10 s apart).
    - Urbania Park at 19:30: there were no chats in 4 game hours and free time was standing at the grill or a
      phone. Now chat partners may be up to 500 px away and walking about, free time picks a chat, a stroll
      round the place or a look at something in a random order: chats and strolls happen."""
    rom = npc_life_rom('npc-testplay')
    syms = json.load(open(os.path.join(KIT, 'mods', 'npc-life', 'code', 'build', 'patch.json')))['symbols']
    cafe, _ = _npc_snaps(rom, 'cafe', 42, 40, 300)
    stacked, held = 0, {}
    longest_held = 0
    for mem in cafe:
        ppl = _npc_people(mem)
        using = [(x, y) for _, _, st, _, x, y in ppl if st == 0x11]
        stacked += sum(1 for i in range(len(using)) for j in range(i + 1, len(using))
                       if abs(using[i][0] - using[j][0]) < 8 and abs(using[i][1] - using[j][1]) < 8)
        k = mem.find(struct.pack('<I', 0x5443414E))
        base = 0x02100000 + k - syms['npc_act']
        ours = set()                                         # actors and their chat partners (actor_t: 28 bytes)
        for a in range(4):
            ent, _w, _n, _o, kind, _s, _u, partner = struct.unpack_from('<IBBBBIII', mem, base + syms['actors'] + 28 * a - 0x02100000)
            ours |= {ent} | ({partner} if kind == 1 else set())
        for e, who, st, ac, x, y in ppl:
            if ac == 0x30 and e not in ours:
                held[who] = held.get(who, 0) + 1
                longest_held = max(longest_held, held[who])
            else:
                held[who] = 0
    park, _ = _npc_snaps(rom, 'urbania', None, 40, 300, clock=(19, 30))
    mem = park[-1]
    k = mem.find(struct.pack('<I', 0x5443414E))
    base = 0x02100000 + k - syms['npc_act']
    more = struct.unpack_from('<12I', mem, base + syms['npc_act'] + 36 - 0x02100000)
    chats, looks, strolls = more[4], more[9], more[11]
    ok = stacked == 0 and longest_held < 3 and chats >= 2 and strolls >= 2
    return ok, 'Café Z-Bach, 40 snapshots: two people using things on one spot %d time(s); longest held with no actor: ' \
        '%d snapshot(s) (under 3); Urbania Park from 19:30: %d chats, %d strolls, %d looks' % (
            stacked, longest_held, chats, strolls, looks)


def p_npc_poses():
    """Borrowed poses (urbz_poses.py, mods/npc-life/poses.json): 27 townspeople had no sit, eat, toilet, shower
    or sleep animation, so NPC Life could only walk them about. The build now makes each missing one from the
    closest-looking person who has it, in the person's colours with their own head (new files, made from the
    game's art at build time). Checked: every person's animation list in RAM points at the new list with the
    new rows, and at Slice O' Life Pizza (pizza.sav, area 51) and Cafe Z-Bach (cafe.sav, 42) NPC Life seats
    someone who had no sit animation before. Screenshot of them sitting: build/proofs/npc-poses-*.png."""
    sys.path.insert(0, os.path.join(KIT, 'verify'))
    import urbz_verify as V
    import urbz_anims as A
    import urbz_poses as Q
    rom, log = build('npc-poses', [os.path.join(KIT, 'mods', 'npc-life')])[:2]
    line = [l for l in log.splitlines() if l.startswith('poses:')]
    lists = struct.unpack('<36I', ram(rom, 1, '0x%08X:144' % (A.ANIM_LISTS + 4 * 31),
                                      start=['--from', 'lobby'])['0x%08X:144' % (A.ANIM_LISTS + 4 * 31)])
    cfg = json.load(open(os.path.join(KIT, 'mods', 'npc-life', 'poses.json')))
    sk = cfg.get('skip', [])
    skip = {int(c): set(gs) for c, gs in sk.items()} if isinstance(sk, dict) else {int(c): None for c in sk}
    want = {}
    for c in range(31, 67):
        if c in skip and skip[c] is None:
            continue
        gs = [g for g in Q.missing(c) if g in cfg.get('groups', []) and g not in (skip.get(c) or ())]
        if gs:
            want[c] = gs
    moved = [c for c in want if lists[c - 31] >= CODE_BASE]
    bad_rows = []
    for c in moved[:4]:                               # (a few people's rows, read back)
        rows = ram(rom, 1, '0x%08X:0x180' % lists[c - 31], start=['--from', 'lobby'])['0x%08X:0x180' % lists[c - 31]]
        ids = []
        for k in range(0, len(rows), 12):
            if rows[k] == 0xC4:
                break
            ids.append(rows[k])
        need = [A.GROUPS[g][1][0] for g in want[c]]
        if not all(a in ids for a in need) or ids[:len(A.anim_ids(c))] != A.anim_ids(c):
            bad_rows.append(c)
    report, sat_new = [], {}
    for save, area, steps in (('pizza', 51, 32), ('cafe', 42, 26)):
        out = tempfile.mkdtemp(prefix='urbz-proof-')
        script = [['wait', 500], ['press', 'B', 4], ['wait', 300], ['press', 'B', 4], ['wait', 60]] + \
            _area_goto(area) + [['wait', 120]] + sum(([['wait', 300], ['shot', 's%02d' % k]] for k in range(steps)), [])
        job = {'rom': os.path.abspath(rom), 'out': out, 'tag': 'snap', 'script': script, 'poke': [],
               'state': V.city_state(os.path.abspath(rom), None, save), 'snap': ['0x02100000:0x100000']}
        res = V.run_child(job, timeout=3000)
        who_sat = {}
        for n, (_, files) in enumerate(res['snaps']):
            mem = open(files[0], 'rb').read()
            rd = lambda a, k: mem[a - 0x02100000:a - 0x02100000 + k]
            e = struct.unpack('<I', rd(0x02121AF0, 4))[0]
            while e and 0x02100000 <= e < 0x02200000:
                t, who = struct.unpack('<HH', rd(e + 8, 4))
                if t == 7 and who in want and 'sit' in want[who] and rd(e + 0x104, 1)[0] == 0x11:
                    who_sat.setdefault(who, n)
                e = struct.unpack('<I', rd(e, 4))[0]
        names = A.names()
        for who, n in who_sat.items():
            sat_new.setdefault(save, []).append(names[who].split()[0])
        if who_sat:
            first = min(who_sat.values())
            shutil.copy(os.path.join(out, 'snap_s%02d.png' % first), os.path.join(OUT, 'npc-poses-%s.png' % save))
        report.append('%s: sat with a borrowed pose: %s' % (save, ', '.join(sat_new.get(save, [])) or 'nobody'))
    ok = bool(line) and len(moved) == len(want) and not bad_rows and len(sat_new) >= 1
    return ok, '%s; lists moved for %d of %d people (rows wrong: %s); %s; build/proofs/npc-poses-*.png' % (
        line[0] if line else 'no poses line in the build log', len(moved), len(want), bad_rows or 'none',
        '; '.join(report))


def p_npc_look():
    """NPC Life, using more of the place (2026-10-09): everyone, not only the 9 with object animations, goes to
    things they can enjoy standing: the grill, a pay phone and the graffiti wall in Urbania Park (also exhibits,
    the crystal ball, TVs, fountains, the jukebox and dance pad elsewhere), faces it and gestures now and then
    for 10-20 s. From out-of-jail.sav (18:30, Urbania Park), 30 snapshots 10 s apart: how many went, how many
    got there, and nobody was stuck."""
    sys.path.insert(0, os.path.join(KIT, 'verify'))
    import urbz_verify as V
    rom = npc_life_rom('npc-look')
    out = tempfile.mkdtemp(prefix='urbz-proof-')
    script = [['wait', 500], ['press', 'B', 4], ['wait', 300], ['press', 'B', 4], ['wait', 60]] + \
        sum(([['wait', 300], ['shot', 's%02d' % k]] for k in range(30)), [])
    job = {'rom': os.path.abspath(rom), 'out': out, 'tag': 'snap', 'script': script, 'poke': [],
           'state': V.city_state(os.path.abspath(rom), None, 'out-of-jail'), 'snap': ['0x02100000:0x100000']}
    res = V.run_child(job, timeout=3000)
    mem = open(res['snaps'][-1][1][0], 'rb').read()
    k = mem.find(struct.pack('<I', 0x5443414E))
    f = struct.unpack_from('<8I', mem, k)
    more = struct.unpack_from('<10I', mem, k + 36)
    looks, rescued, finished = more[9], f[4], f[2]
    ok = looks >= 5 and rescued * 2 <= looks
    return ok, 'went to look at something: %d, gave up on the way: %d, actions finished: %d (sent %d)' % (
        looks, rescued, finished, f[1])


def p_max_needs():
    """Max Needs (a testing aid, mods/max-needs): it starts off, and the player's needs go down as usual; switched
    on on the Mods page (CORE switch poke), all 8 stay at 100. From the apartment save, 3,000 frames each."""
    rom = build('max-needs', [os.path.join(KIT, 'mods', 'max-needs')])[0]
    start = ['--from', 'apartment']                 # needs don't drop in the city save's tutorial
    off = ram(rom, 3000, '0x02141204:32', start=start)['0x02141204:32']
    low = [v >> 24 for v in struct.unpack('<8i', off)]
    on = ram(rom, 3000, '0x02141204:32', pokes=[core_request(rom, 0, 1)], start=start)
    full = [v >> 24 for v in struct.unpack('<8i', on['0x02141204:32'])]
    ok = full == [100] * 8 and low and min(low) < 100
    return ok, 'as installed (off): needs %s; switched on: %s' % (low, full)


def p_save_without_mod():
    """A save holding things a mod added (a placed Dog Basket and Cat Bed, Pet Treats in Pockets), loaded by a
    build without that mod (npc-life only): the screen used to go black. The core now sets those things aside
    when it reads the save (code/core/objguard.c, kept in the mod block as "OBJS"); saved there and loaded
    again with the mod, they're all back where they were."""
    rom_with = build('save-with', [os.path.join(KIT, 'mods', m) for m in ('npc-life', 'pets')])[0]
    rom_without = build('save-without', [os.path.join(KIT, 'mods', 'npc-life')])[0]
    work = tempfile.mkdtemp(prefix='urbz-proof-')
    load = _load()
    save = json.load(open(SAVEGAME))

    def place(steps):
        return [["touch", 236, 166, 8], ["wait", 90], ["touch", 84, 75, 8], ["wait", 90], ["touch", 131, 36, 8],
                ["wait", 30], ["touch", 131, 36, 8], ["wait", 90], ["touch", 236, 166, 8], ["wait", 60]] + \
            sum(([["press", k, 12], ["wait", 20]] for k in steps), []) + [["press", "A", 6], ["wait", 200]]

    def play(rom, sav, script, name):
        p = os.path.join(work, name + '.json')
        json.dump(script + save, open(p, 'w'))
        out = os.path.join(work, name + '.sav')
        run(VERIFY + ['play', rom, '--sav', sav, '--script', p, '--save', os.path.join(work, name + '.dst'),
                      '--export-sav', out])
        return out

    def look(rom, sav, shot):
        vals, ev = _ram_run(rom, sav, load + [['wait', 600], ['shot', shot]], WORLD)
        mem = vals[WORLD]
        rd = lambda a, n: mem[a - 0x02100000:a - 0x02100000 + n]
        node, objs = struct.unpack('<I', rd(0x0214490C, 4))[0], []
        while node and 0x02100000 <= node < 0x02200000 and len(objs) < 400:
            objs.append(struct.unpack('<H', rd(node + 8, 2))[0])
            node = struct.unpack('<I', rd(node, 4))[0]
        pockets = [struct.unpack_from('<H', rd(0x0214188C, 48), 6 * k)[0] for k in range(min(rd(0x02141338, 1)[0], 8))]
        k = vals[HEAP_SCAN].find(struct.pack('<I', 0x45524F43))
        f = struct.unpack_from('<21I', vals[HEAP_SCAN], k) if k >= 0 else (0,) * 21
        _shot(ev, shot, 'save-without-mod-%s.png' % shot)
        return sorted(o for o in objs if o >= 386), pockets, len(objs), f[17], f[18]

    pokes = [['poke', '0x02141338=03'],
             ['poke', '0x0214188C=' + struct.pack('<HIHIHI', 397, 0, 398, 0, 396, 0).hex()]]
    made = play(rom_with, os.path.join(KIT, 'verify', 'saves', 'apartment.sav'),
                load + pokes + [['wait', 30]] + place(['RIGHT'] * 2) + place(['DOWN'] * 3), 'made')
    a = look(rom_with, made, 'with')
    b = look(rom_without, made, 'without')
    resaved = play(rom_without, made, load + [['wait', 300]], 'resaved')
    c = look(rom_with, resaved, 'back')
    ok = a[:2] == ([397, 398], [396]) and b[:2] == ([], []) and b[2] > 0 and b[3] == 3 and \
        c[:2] == ([397, 398], [396]) and c[4] == 3
    return ok, 'with the mod: new things placed %s, Pockets %s; without it: placed %s (objects in the room %d), ' \
        'Pockets %s, set aside %d; saved there, loaded with the mod again: placed %s, Pockets %s (put back %d); ' \
        'build/proofs/save-without-mod-*.png' % (a[0], a[1], b[0], b[2], b[1], b[3], c[0], c[1], c[4])


PLAYER_MODS = ('npc-life', 'pets', 'more-furniture', 'max-needs', 'bug-fixes')


def p_game_intact():
    """The game stays itself with every player mod on (npc-life, pets, more-furniture, max-needs, bug-fixes): nothing of
    the game's is removed or changed, only added to.
    - Static, from the generated tables: the game's 386 objects (all 7 moved tables), its 7 critter kinds and
      its 8,311 strings are byte for byte the game's; shop lists only gain stock slots (still "pick at random").
    - In the game: after midnight the shops that sell new things stock more (Drifter Woods 3 -> up to 6, the
      Bayou Bazaar 4 -> up to 8, the furniture shop 3 -> up to 6), never the same thing twice on a shelf (the
      game's own pick added a second copy once it ran out of goods; that slot now stays empty), and their own
      goods are still among them over a week; a Chicken bought before still turns into a walking chicken."""
    import urbz_objects as O, urbz_pets as PT
    rom = build('all-mods', [os.path.join(KIT, 'mods', m) for m in PLAYER_MODS])[0]
    arm9 = O.game_arm9(PROJ)
    bad = []
    gen = os.path.join(KIT, 'build')
    blob = open(os.path.join(gen, 'new-objects', 'code', 'build', 'patch.bin'), 'rb').read()
    syms = json.load(open(os.path.join(gen, 'new-objects', 'code', 'build', 'patch.json')))['symbols']
    for name, addr, stride, count in O.TABLES:
        a, b = arm9[addr - O.ARM9_BASE:addr - O.ARM9_BASE + stride * count], blob[syms['obj_' + name]:][:stride * count]
        if a != b:
            rows = [i for i in range(count) if a[i * stride:(i + 1) * stride] != b[i * stride:(i + 1) * stride]]
            bad.append('objects %s rows %s' % (name, rows[:8]))
    shelves = {}
    for shop in range(O.N_SHOPS):
        if 'shop_items_%d' % shop in syms:
            cap, n0, _, _, ptr = struct.unpack_from('<BBBBI', arm9, O.SHOP_DEFS + 8 * shop - O.ARM9_BASE)
            items = struct.unpack_from('<%dH' % n0, blob, syms['shop_items_%d' % shop])
            orig = struct.unpack_from('<%dH' % n0, arm9, ptr - O.ARM9_BASE)
            if items != orig:
                bad.append('shop %d items changed' % shop)
            shelves[shop] = n0
    pblob = open(os.path.join(gen, 'new-pets', 'code', 'build', 'patch.bin'), 'rb').read()
    psyms = json.load(open(os.path.join(gen, 'new-pets', 'code', 'build', 'patch.json')))['symbols']
    for name, addr, size in (('crit_table', PT.CRIT_TABLE, PT.ROW), ('crit_anims', PT.CRIT_ANIMS, PT.ANIM_ROW),
                             ('crit_palettes', PT.CRIT_PALETTES, 4)):
        if arm9[addr - O.ARM9_BASE:addr - O.ARM9_BASE + size * PT.N_KINDS] != pblob[psyms[name]:psyms[name] + size * PT.N_KINDS]:
            bad.append('critter table %s' % name)
    from urbz_text import project_strings, read_tsv
    n_game = len(project_strings(PROJ))
    for md in [os.path.join(KIT, 'mods', m) for m in PLAYER_MODS] + [os.path.join(gen, g) for g in ('new-pets', 'new-objects')]:
        tsv = os.path.join(md, 'text', 'strings.tsv')
        if os.path.exists(tsv):
            old = sorted(k for k in read_tsv(tsv) if k < n_game)
            if old:
                bad.append('%s changes strings %s' % (os.path.basename(md), old[:8]))
    # In the game: a week of restocks from the apartment save (clock set to just before midnight each run)
    work = tempfile.mkdtemp(prefix='urbz-proof-')
    seen = {4: set(), 9: set(), 18: set()}
    counts = {}
    sav = os.path.join(KIT, 'verify', 'saves', 'apartment.sav')
    late = os.path.join(work, 'late.sav')
    run([sys.executable, os.path.join(KIT, 'kit', 'urbz_save.py'), 'set', sav, late, '--clock', '23:55'])
    heads = [('0x%08X:8' % (0x02141280 + 8 * L)) for L in seen]
    vals, _ = _ram_run(rom, late, _load() + [['wait', 60]], *heads)
    slots = {L: struct.unpack('<BBHI', vals['0x%08X:8' % (0x02141280 + 8 * L)])[3] for L in seen}
    doubles, goods, week18 = [], {}, []
    for day in range(7):
        script = _load() + [['poke', '0x0214112C=%s' % struct.pack('<h', 3 + day).hex()],
                            ['poke', '0x02146EFC=%s' % struct.pack('<i', 1 + 5 * day).hex()],
                            ['wait', 900]]   # (the random numbers moved on a bit each day: the same start rolls the same)
        vals, _ = _ram_run(rom, late, script, *(heads + ['0x%08X:48' % slots[L] for L in seen]))
        for L in seen:
            n, cap, _, ptr = struct.unpack('<BBHI', vals['0x%08X:8' % (0x02141280 + 8 * L)])
            counts.setdefault(L, set()).add(n)
            seen[L].add(ptr)
            items = [struct.unpack_from('<H', vals['0x%08X:48' % slots[L]], 6 * k)[0] for k in range(n)]
            if len(set(items)) < len(items):
                doubles.append('day %d list %d: %s' % (day, L, items))
            if day == 6:
                goods[L] = items
            if L == 18:
                week18.append(items)
    r = ram(rom, 10, '0x02141338:4', HEAP_SCAN, pokes=['0x02141338=02', '0x02141892=e1000000'],
            script=place_script(), start=['--city', '--goto', '68'])
    chicken = 1 in [k for _, k in critters(r[HEAP_SCAN])]
    old_goods = {L: [o for o in goods[L] if o < O.N_GAME] for L in goods}
    ok = not bad and chicken and all(old_goods[L] for L in goods) and max(counts[18]) > 3 and max(counts[9]) > 4 \
        and not doubles
    return ok, 'differences: %s; shelf sizes after midnight: %s; the same thing twice on a shelf: %s; game goods ' \
        'on them (day 7): %s; new goods: %s; Drifter Woods each day: %s; chicken placed: %s' % (
            bad or 'none', {L: sorted(c) for L, c in counts.items()}, doubles or 'never', old_goods,
            {L: [o for o in goods[L] if o >= O.N_GAME] for L in goods}, week18, chicken)


def _concat(*scripts):
    p = os.path.join(tempfile.mkdtemp(prefix='urbz-proof-'), 'all.json')
    json.dump(sum((json.load(open(s)) for s in scripts), []), open(p, 'w'))
    return p


# ---- Walk Style (2026-11-19) ------------------------------------------------------------------------------
WALK_MAGIC = 0x4B4C4157          # 'WALK': mods/walk-style/code/main.c
WALK_STYLES = [("Game's own", None), ('Normal', 0x0A), ('Streetie', 0x0E), ('Nerdie', 0x0C), ('Richie', 0x0D), ('Artsie', 0x0B)]


def p_walk_style():
    """Walk Style (mods/walk-style): real taps open Options > Mods > Walk Style, whose page shows the four Rep
    group pictures (core: mod_page_t.icon); tapping Nerdies picks it, tapping it again goes back to the game's
    own, and L from there wraps to Artsie (the core passes R / L to pages that fit): style 5. Then for every style the player walks (left, then down) and
    the answer of walk_pick at its call in player_play_anim (r0 at 0x02037934) is the style's animation. A sheet
    of each walk mid-step: build/proofs/walk-style-walks.png; the page: walk-style-page.png."""
    from PIL import Image, ImageDraw
    rom = build('walk-style', [os.path.join(KIT, 'mods', 'walk-style')])[0]
    _, addr = find_magic(rom, 1, WALK_MAGIC, 16)
    taps = [['wait', 30], ['touch', 128, 180, 8], ['wait', 60], ['touch', 61, 120, 8], ['wait', 60],
            ['touch', 192, 28, 8], ['wait', 60], ['touch', 86, 124, 8], ['wait', 40], ['shot', 'page'],
            ['touch', 86, 124, 8], ['wait', 40], ['press', 'L', 4], ['wait', 30]]
    p = os.path.join(tempfile.mkdtemp(prefix='urbz-proof-'), 's.json')
    json.dump(taps, open(p, 'w'))
    out = run(VERIFY + ['ram', rom, '--city', '--script', p, '--frames', '1', '--read', '0x%08X:16' % addr])
    picked = bytes.fromhex([l for l in out.splitlines() if ' = ' in l][0].split(' = ')[1].strip())[4]
    _shot(out.strip().splitlines()[-1].split('evidence: ')[-1], 'page', 'walk-style-page.png')
    json.dump([['wait', 30], ['press', 'LEFT', 60], ['press', 'DOWN', 60]], open(p, 'w'))
    sheet_script = [['wait', 30], ['hold', 'LEFT']] + sum([[['wait', 5], ['shot', 'f%d' % k]] for k in range(6)], []) +         [['release', 'LEFT']]
    q = os.path.join(os.path.dirname(p), 'sheet.json')
    json.dump(sheet_script, open(q, 'w'))
    sheet = Image.new('RGB', (80 + 6 * 128, len(WALK_STYLES) * 160), 'white')
    d = ImageDraw.Draw(sheet)
    ok, res = picked == 5, []
    for i, (name, want) in enumerate(WALK_STYLES):
        poke = ['--poke', '0x%08X=%02x' % (addr + 4, i)]
        w = run(VERIFY + ['watch', rom, '--city', '--script', p, '--frames', '10', '--hook', 'exec:0x02037934'] + poke)
        got = sorted({int(h[5], 16) for h in (l.split() for l in w.splitlines())
                      if len(h) >= 7 and h[0].isdigit() and h[1] == 'exec'} - {4})
        ok = ok and got == [want if want else 0x0A]            # this save's player has no group walk: the game says 0x0A
        res.append('%s %s' % (name, '/'.join('%02x' % g for g in got)))
        ev = run(VERIFY + ['ram', rom, '--city', '--script', q, '--frames', '1', '--read', '0x02000000:4'] + poke)
        ev = ev.strip().splitlines()[-1].split('evidence: ')[-1]
        d.text((4, i * 160 + 70), name, fill='black')
        for k in range(6):
            f = glob.glob(os.path.join(ev, '*_f%d.png' % k))
            if f:
                im = Image.open(f[0]).crop((100, 50, 164, 130)).resize((128, 160), 0)
                sheet.paste(im, (80 + k * 128, i * 160))
    sheet.save(os.path.join(OUT, 'walk-style-walks.png'))
    return ok, 'style after tap Nerdies, tap again, L: %d (5 = Artsie); walk animation per style: %s; build/proofs/walk-style-*.png' % (
        picked, ', '.join(res))


QS_MAGIC = 0x41545351                          # 'QSTA': mods/quick-start's state


def _qs_state(rom, sav, frames=200, script=None):
    """Quick Start's state after a power-on with `sav` (None = blank cartridge): (dict, evidence dir)."""
    reg = '0x%08X:0x8000' % CODE_BASE
    cmd = VERIFY + ['ram', rom, '--frames', str(frames), '--read', reg] + (['--sav', sav] if sav else [])
    if script:
        cmd += ['--script', script]
    out = run(cmd)
    b = bytes.fromhex([l for l in out.splitlines() if l.startswith(reg)][0].split(' = ')[1].strip())
    i = b.find(struct.pack('<I', QS_MAGIC))
    if i < 0:
        raise RuntimeError('quick-start state not found')
    v = struct.unpack_from('<4B4H2B', b, i + 4)
    st = dict(zip('choice from_save did slot stamp1 stamp2 next scans valid1 valid2'.split(), v))
    st['addr'] = CODE_BASE + i
    return st, out.strip().splitlines()[-1].split('evidence: ')[-1]


def p_quick_start():
    """Quick Start (mods/quick-start): no logos, no title menu. From power-on with city.sav (slot 1 only) and no
    input, game_start runs in load mode (r0 1, mode 5) in under 120 frames (the normal way, with the presses of
    verify/scripts/loadgame.json, is about 2,040) and the city is drawn (build/proofs/quick-start-city.png).
    The page (Options > Mods > Quick Start, R) changes the choice; a game saved with the choice "Slot 2" keeps it
    (4 bytes in the slot's mod data) and the next power-on reads it from the cartridge: slot 2 is empty, so the
    title. Saves with both slots (slot 2 = a copy of slot 1, other choices and save numbers): "Last saved" loads
    the slot saved last, "Slot 1" slot 1, "Title screen" the title. Holding SELECT and a blank cartridge: the title."""
    import urbz_save as us
    rom = build('quick-start', [os.path.join(KIT, 'mods', 'quick-start')])[0]
    city = os.path.join(KIT, 'verify', 'saves', 'city.sav')
    tmp = tempfile.mkdtemp(prefix='urbz-proof-')

    def script(name, steps):
        p = os.path.join(tmp, name + '.json')
        json.dump(steps, open(p, 'w'))
        return p

    res, ok = [], True
    w = run(VERIFY + ['watch', rom, '--sav', city, '--frames', '300', '--hook', 'exec:0x0204BA98',
                      '--script', script('shot', [['wait', 299], ['shot', 'city']])])
    hits = [l.split() for l in w.splitlines() if l.strip()[:1].isdigit() and ' exec ' in l]
    start = [int(h[0]) for h in hits if h[1] == 'exec' and int(h[5], 16) == 1 and h[6] == '5']
    _shot(w.strip().splitlines()[-1].split('evidence: ')[-1], 'city', 'quick-start-city.png')
    ok = ok and bool(start) and start[0] < 120
    res.append('load from power-on at frame %s' % (start[0] if start else 'never'))

    st, ev = _qs_state(rom, city, 1, script('page', [
        ['wait', 300], ['touch', 128, 180, 8], ['wait', 60], ['touch', 61, 120, 8], ['wait', 60],
        ['touch', 192, 28, 8], ['wait', 60], ['press', 'R', 4], ['wait', 40], ['shot', 'page']]))
    _shot(ev, 'page', 'quick-start-page.png')
    ok = ok and st['did'] == 1 and st['slot'] == 0 and st['choice'] == 1
    res.append('loaded slot %d, page R -> choice %d' % (st['slot'] + 1, st['choice']))

    addr = st['addr']
    save = json.load(open(os.path.join(KIT, 'verify', 'scripts', 'savegame.json')))
    sav = play_export(rom, 'quick-start-saved', ['--sav', city],
                      script('save', [['wait', 300], ['poke', '0x%08X=02' % (addr + 4)]] + save))
    buf = bytearray(open(sav, 'rb').read())
    s0, s1, n = us.SLOTS[0], us.SLOTS[1], us.SLOT_SIZE
    mine = [d for h, d in (us.mod_block(buf[s0:s0 + n]) or []) if len(d) == 4]
    ok = ok and mine == [b'\x02\x00\x01\x00']
    res.append('saved data %s' % (mine[0].hex() if mine else 'none'))
    st, _ = _qs_state(rom, sav)
    ok = ok and st['choice'] == 2 and st['from_save'] == 1 and st['did'] == 2
    res.append('"Slot 2" read back at power-on: title (did %d)' % st['did'])

    def two(c1, n1, c2, n2):
        x = bytearray(buf)
        x[s1:s1 + n] = x[s0:s0 + n]
        for s, c, k in ((s0, c1, n1), (s1, c2, n2)):
            i = bytes(x[s:s + n]).find(b'\x02\x00\x01\x00')
            x[s + i:s + i + 4] = bytes([c, 0, k & 255, k >> 8])
            us.fix_block(x, s, n)
        p = os.path.join(tmp, 'two-%d%d%d%d.sav' % (c1, n1, c2, n2))
        open(p, 'wb').write(x)
        return p

    for label, sv, want in (('last saved (slot 2 newer)', two(0, 1, 0, 5), (1, 1)),
                            ('slot 1', two(1, 9, 0, 5), (1, 0)), ('title screen', two(3, 9, 0, 5), (2, None))):
        st, _ = _qs_state(rom, sv)
        got = (st['did'], st['slot'] if st['did'] == 1 else None)
        ok = ok and got == want and st['valid1'] == st['valid2'] == 1
        res.append('%s: %s' % (label, 'slot %d' % (got[1] + 1) if got[0] == 1 else 'title'))
    st, ev = _qs_state(rom, two(0, 1, 0, 5), 1, script('toggle', [            # off and on: mod_on_enable reads
        ['wait', 300], ['touch', 128, 180, 8], ['wait', 60], ['touch', 61, 120, 8], ['wait', 60],  # the slots again
        ['touch', 61, 28, 8], ['wait', 60], ['touch', 61, 28, 8], ['wait', 60], ['touch', 226, 120, 8], ['wait', 30],
        ['touch', 128, 180, 8], ['wait', 30], ['press', 'LEFT', 60], ['wait', 30], ['shot', 'walk']]))
    ok = ok and st['scans'] == 2 and st['stamp1'] == 1 and st['stamp2'] == 5 and st['next'] > 5
    res.append('switched off and on in the city: slots read %d times (save numbers %d, %d)' % (
        st['scans'], st['stamp1'], st['stamp2']))
    st, ev = _qs_state(rom, city, 300, script('select', [['hold', 'SELECT'], ['wait', 80], ['release', 'SELECT'],
                                                        ['wait', 200], ['shot', 'title']]))
    _shot(ev, 'title', 'quick-start-select.png')
    ok = ok and st['did'] == 3
    st, _ = _qs_state(rom, None)
    ok = ok and st['did'] == 2
    res.append('SELECT held: title; blank cartridge: title (did %d)' % st['did'])
    return ok, '; '.join(res) + '; build/proofs/quick-start-*.png'


def _topic_changes(person):
    """{topic code: relationship change} from the original ROM's reply table (docs/systems.md "Chats")."""
    import ndspy.rom
    a = bytes(ndspy.rom.NintendoDSRom.fromFile(os.path.join(PROJ, 'base.nds')).arm9)
    t = 0x02114698 + (person - 31) * 0x274 - 0x02000000
    offs = {c: c * 8 for c in range(0x43)}
    offs.update({0x15: 0xB0, 0x16: 0xA8, 0x43: 0x230, 0x46: 0x238})
    return {c: struct.unpack_from('<b', a, t + o + 4)[0] for c, o in offs.items()}


def _rep_bonus(rep, person):
    """rep_bonus(rep_groups, rep_group_of(person)) (0x0207CC3C / 0x0207CCC0), from 0x02141240:0x18 and the ROM."""
    import ndspy.rom
    a = bytes(ndspy.rom.NintendoDSRom.fromFile(os.path.join(PROJ, 'base.nds')).arm9)
    g = next((i for i in range(4) if person in struct.unpack_from('<8i', a, 0x020F6F34 - 0x02000000 + i * 32)), 4)
    if g == 4:
        return 0
    v, mine = struct.unpack_from('<b', rep, g)[0], struct.unpack_from('<i', rep, 0x14)[0] == g
    return (-1 if v < -1 else 0) - (v < (-4 if mine else -5)) + (v > (0 if mine else 1)) + (v > (6 if mine else 7))


def p_friendly_topics():
    """Friendly Topics (mods/friendly-topics): every chat shows a topic the person likes. At Slice O' Life Pizza,
    a chat with Lottie Cash (48), then FRIENDLY STUFF twice (its sub-menu, then back) deals three new topics, 12
    times. Each deal is checked against the ROM's reply table plus the Rep bonus: at least one choice raises the
    relationship. The mod's counters say how many deals the game's own draw had none (the mod changed one).
    build/proofs/friendly-topics.png is the first deal the mod changed."""
    import urbz_verify as V
    mod = os.path.join(KIT, 'mods', 'friendly-topics')
    rom, log = build('friendly-topics', [mod])[:2]
    base = int(re.search(r'code mod friendly-topics: .* at ([0-9a-f]{8})', log).group(1), 16)
    ft = base + json.load(open(os.path.join(mod, 'code', 'build', 'patch.json')))['symbols']['friendly_topics']
    state = V.city_state(os.path.abspath(rom))
    who = 48
    job = lambda script, snap: {'rom': os.path.abspath(rom), 'out': tempfile.mkdtemp(prefix='urbz-proof-'),
                                'tag': 'snap', 'poke': [], 'state': state, 'goto': (51, 0),
                                'script': [['wait', 120]] + script, 'snap': snap}
    w = _world_full(open(V.run_child(job([['shot', 'x']], [MEM_HI]))['snaps'][0][1][0], 'rb').read())
    pl = [e for e in w if e[1] == 0][0]
    pe = [e for e in w if e[1] == 7 and e[2] == who]
    if not pe:
        return False, 'Lottie Cash (48) is not at the pizza place in this city state'
    px, py = pe[0][3], pe[0][4]
    pos = lambda x, y: struct.pack('<iiii', x << 16, y << 16, x << 16, y << 16).hex()
    hold = [['poke', '0x%08X=%s' % (pl[0] + 0x18, pos(px, py + 14))], ['poke', '0x%08X=00' % (pl[0] + 0x12)],
            ['poke', '0x%08X=%s' % (pe[0][0] + 0x18, pos(px, py))],
            ['poke', '0x02141204=' + '00000064' * 8], ['wait', 4]]          # all needs full: low needs refuse chats
    steps = hold * 5 + [['press', 'A', 4]] + hold * 15 + [['press', 'A', 4], ['wait', 60], ['shot', 'deal0']]
    for r in range(1, 12):
        steps += [['touch', 140, 169, 4], ['wait', 40], ['touch', 140, 169, 4], ['wait', 50], ['shot', 'deal%d' % r]]
    res = V.run_child(job(steps, ['0x021474F8:0x18', '0x%08X:0x18' % ft, '0x02141240:0x18']), timeout=1200)
    change = _topic_changes(who)
    deals, bad, fixed_at, last = [], [], None, None
    for name, files, *_ in res['snaps']:
        talk, cnt, rep = (open(f, 'rb').read() for f in files)
        opts, counts = talk[0x10:0x14], struct.unpack_from('<5I', cnt)
        bonus = _rep_bonus(rep, who)
        best = max((change[c] + bonus for c in opts if c in change), default=None)
        deals.append(best)
        if struct.unpack_from('<I', talk)[0] != who or opts[3] != 0x4A or best is None or best <= 0:
            bad.append('%s %s' % (name, opts.hex()))
        if fixed_at is None and counts[3] > (last or (0,) * 5)[3]:
            fixed_at = name
            shot = [f for f in glob.glob(os.path.join(os.path.dirname(files[0]), '*_%s.png' % name))]
            if shot:
                shutil.copy(shot[0], os.path.join(OUT, 'friendly-topics.png'))
        last = counts
    picks, already, fixed = last[1], last[2], last[3]
    ok = not bad and picks == 12 and already + fixed + last[4] == picks and fixed >= 1
    return ok, ('12 deals with Lottie Cash: best relationship change shown %s; the game\'s draw already had a liked '
                'topic %d time(s), the mod put one in %d time(s) (first: %s)%s; build/proofs/friendly-topics.png') % (
        deals, already, fixed, fixed_at, '; NO liked topic: %s' % bad if bad else '')


def p_better_chat():
    """Better Chat (mods/better-chat), with Friendly Topics on too. At Slice O' Life Pizza, a chat with Lottie Cash
    (48) where the mod acts as if the game dealt a "!" and a "?" (test switch `force`): the rows hold 3 normal
    topics + FRIENDLY STUFF and the two codes sit on the arrows; UP from the first row / RIGHT / DOWN move the
    focus; one tap on a topic confirms it (a reply starts); after the reply the first
    topic is selected (the reply ended with a touch on the rows, not A); one tap on the "!" arrow starts the game's
    own reply to it."""
    setup = _better_chat_setup()
    if isinstance(setup, str):
        return False, setup
    bc, job, opening = setup
    S = lambda name: ['shot', name]
    steps = [['poke', '0x%08X=01' % (bc + 22)]] + opening + [S('open'),
        ['press', 'UP', 4], ['wait', 6], S('up'), ['press', 'RIGHT', 4], ['wait', 6], S('right'), ['press', 'DOWN', 4], ['wait', 6], S('down'),
        ['touch', 128, 104, 3], ['wait', 40], S('reply'),
        ['wait', 60], ['touch', 60, 150, 3], ['wait', 90], S('after'),
        ['touch', 100, 22, 3], ['wait', 50], S('arrow')]
    res = V_run(job(steps, ['0x%08X:0x20' % bc, '0x02147508:4', '0x027C0000:0x180']))
    got = {}
    for name, files, *_ in res['snaps']:
        b, o, d = (open(f, 'rb').read() for f in files)
        got[name] = dict(spec=tuple(b[4:6]), foc=struct.unpack('b', b[6:7])[0], taps=b[23], doubles=b[24], opts=tuple(o),
                         sel=struct.unpack_from('<i', d, 0x78)[0], st=struct.unpack_from('<I', d, 0x84)[0],
                         scr=b[29], now=struct.unpack_from('<I', d, 4)[0])
    g = got
    errs = []
    o = g['open']
    if o['spec'] != (0x4E, 0x53) or any(c in (0x4E, 0x53, 0x54) for c in o['opts'][:3]) or o['opts'][3] != 0x4A:
        errs.append('open: %s' % (o,))
    if (g['up']['foc'], g['right']['foc'], g['down']['foc'], g['down']['sel']) != (0, 1, -1, 0):
        errs.append('focus up/right/down: %s' % ([g[k]['foc'] for k in ('up', 'right', 'down')],))
    if not (g['reply']['st'] != 0 and g['reply']['doubles'] == 1):
        errs.append('one tap did not confirm: %s' % (g['reply'],))
    if not (g['after']['st'] == 0 and g['after']['sel'] == 0):
        errs.append('a touch on the rows did not end the reply, or the first topic is not selected: %s' % (g['after'],))
    if not (g['arrow']['st'] != 0 and g['arrow']['doubles'] == 2 and g['arrow']['spec'][0] == 0):
        errs.append('one tap on the "!" arrow: %s' % (g['arrow'],))
    for n in ('open', 'up', 'reply', 'after', 'arrow'):
        shot = glob.glob(os.path.join(os.path.dirname(res['snaps'][0][1][0]), '*_%s.png' % n))
        if shot and n in ('up', 'reply'):
            shutil.copy(shot[0], os.path.join(OUT, 'better-chat-%s.png' % n))
    return not errs, ('3 normal topics + FRIENDLY STUFF with "!" "?" on the arrows, focus up/right/down, tap selects, '
                      'one tap confirms, a touch ends a reply, first topic after it, "!" arrow confirms (screens: built %d, run %d); build/proofs/better-chat-up.png, '
                      'better-chat-reply.png' % (g['open']['scr'], g['open']['now'])) if not errs else '; '.join(errs)
def _better_chat_setup():
    """A chat with Lottie Cash (48) at Slice O' Life Pizza for the Better Chat proofs: (better_chat address, job maker,
    the steps that walk up to her and open the chat), or an error text."""
    import urbz_verify as V
    mods = [os.path.join(KIT, 'mods', m) for m in ('better-chat', 'friendly-topics')]
    rom, log = build('better-chat', mods)[:2]
    base = int(re.search(r'code mod better-chat: .* at ([0-9a-f]{8})', log).group(1), 16)
    bc = base + json.load(open(os.path.join(mods[0], 'code', 'build', 'patch.json')))['symbols']['better_chat']
    state = V.city_state(os.path.abspath(rom))
    who = 48
    job = lambda script, snap: {'rom': os.path.abspath(rom), 'out': tempfile.mkdtemp(prefix='urbz-proof-'),
                                'tag': 'snap', 'poke': [], 'state': state, 'goto': (51, 0),
                                'script': [['wait', 120]] + script, 'snap': snap}
    w = _world_full(open(V.run_child(job([['shot', 'x']], [MEM_HI]))['snaps'][0][1][0], 'rb').read())
    pl = [e for e in w if e[1] == 0][0]
    pe = [e for e in w if e[1] == 7 and e[2] == who]
    if not pe:
        return 'Lottie Cash (48) is not at the pizza place in this city state'
    px, py = pe[0][3], pe[0][4]
    pos = lambda x, y: struct.pack('<iiii', x << 16, y << 16, x << 16, y << 16).hex()
    hold = [['poke', '0x%08X=%s' % (pl[0] + 0x18, pos(px, py + 14))], ['poke', '0x%08X=00' % (pl[0] + 0x12)],
            ['poke', '0x%08X=%s' % (pe[0][0] + 0x18, pos(px, py))],
            ['poke', '0x02141204=' + '00000064' * 8], ['wait', 4]]
    return bc, job, hold * 5 + [['press', 'A', 4]] + hold * 15 + [['press', 'A', 4], ['wait', 60]]


def p_better_chat_four():
    """Better Chat's option "4 topics" (poked on, with the "!" and "?" forced as in better-chat): the rows hold 4
    normal topics, FRIENDLY STUFF sits on the green tick; UP, RIGHT, RIGHT moves the focus to it; one tap on the
    tick opens FRIENDLY STUFF's sub-menu; its BACK row deals a new topic list, again 4 topics + FRIENDLY STUFF on the tick."""
    setup = _better_chat_setup()
    if isinstance(setup, str):
        return False, setup
    bc, job, opening = setup
    S = lambda name: ['shot', name]
    steps = [['poke', '0x%08X=01' % (bc + 22)], ['poke', '0x%08X=01' % (bc + 31)]] + opening + [S('open'),
        ['press', 'UP', 4], ['wait', 6], ['press', 'RIGHT', 4], ['wait', 6], ['press', 'RIGHT', 4], ['wait', 6], S('tick'),
        ['touch', 212, 22, 3], ['wait', 60], S('friendly'),
        ['touch', 60, 167, 3], ['wait', 60], S('back')]
    res = V_run(job(steps, ['0x%08X:0x24' % bc, '0x02147508:4', '0x027C0000:0x180']))
    got = {}
    for name, files, *_ in res['snaps']:
        b, o, d = (open(f, 'rb').read() for f in files)
        got[name] = dict(spec=tuple(b[4:6]) + (b[33],), foc=struct.unpack('b', b[6:7])[0], doubles=b[24],
                         opts=tuple(o), sel=struct.unpack_from('<i', d, 0x78)[0], st=struct.unpack_from('<I', d, 0x84)[0])
        shot = glob.glob(os.path.join(os.path.dirname(files[0]), '*_%s.png' % name))
        if shot:
            shutil.copy(shot[0], os.path.join(OUT, 'better-chat-four-%s.png' % name))
    g, errs = got, []
    o = g['open']
    if o['spec'] != (0x4E, 0x53, 0x4A) or any(c in (0x4A, 0x4E, 0x53, 0x54) for c in o['opts']) or len(set(o['opts'])) != 4:
        errs.append('open: %s' % (o,))
    if g['tick']['foc'] != 2:
        errs.append('UP RIGHT RIGHT: %s' % (g['tick'],))
    f = g['friendly']
    if not (f['st'] == 1 and f['opts'][0] == 0x4B and f['opts'][3] == 0x4A):
        errs.append('one tap on the tick did not open FRIENDLY STUFF: %s' % (f,))
    b = g['back']
    if not (b['st'] == 0 and b['spec'][2] == 0x4A and not any(c in (0x4A, 0x4E, 0x53, 0x54) for c in b['opts'])):
        errs.append('back from FRIENDLY STUFF: %s' % (g['back'],))
    return not errs, ('4 normal topics, FRIENDLY STUFF on the tick, focus moves to it, one tap opens its sub-menu, its '
                      'BACK deals 4 again; build/proofs/better-chat-four-*.png') if not errs else '; '.join(errs)


def V_run(j):
    import urbz_verify as V
    return V.run_child(j, timeout=1200)




CRATE_READS = ['0x02141328:2', '0x02141730:12', '0x02141338:1', '0x0214188C:12', '0x02141FEC:4', '0x02141230:2']


def p_magic_lamp_room():
    """Magic Lamp Room (mods/magic-lamp-room): the genie's room (area 44) counts as a home. A Country Class Chair (136)
    in Pockets, double-tap, walk, A: with the mod it is placed (Pockets 2 -> 1, one chair entity in the room), without
    it the game says "You cannot place this item here!" (Pockets stay 2, no chair). Then the street (area 0) and back:
    the chair is still there (the game packs it into its store and respawns it). Shots: verify/evidence (placed, back)."""
    mod = os.path.join(KIT, 'mods', 'magic-lamp-room')
    res = {}

    def chairs(heap):
        return [k for k in range(0, len(heap) - 0x148, 4)
                if struct.unpack_from('<HH', heap, k + 8) == (5, 136) and struct.unpack_from('<H', heap, k + 0x146)[0] == 136]
    for name, mods in (('with', [mod]), ('without', [])):
        rom = build('magic-lamp-' + name, mods)[0]
        extra = _area_goto(0) + _area_goto(44)
        r = ram(rom, 10, '0x02141338:4', '0x02141FEC:4', HEAP_SCAN, pokes=pocket_pokes(136),
                script=place_script(extra), start=['--city', '--goto', '44'])
        res[name] = (r['0x02141338:4'][0], struct.unpack('<I', bytes(r['0x02141FEC:4'][:4]))[0], len(chairs(r[HEAP_SCAN])))
    ok = res['with'] == (1, 44, 1) and res['without'] == (2, 44, 0)
    return ok, ('(Pockets, area, chairs in the room after the street and back) with the mod %s, without %s '
                '(Pockets were 2)') % (res['with'], res['without'])


def p_moving_crate():
    """Moving Crate (mods/moving-crate): the crate stays, holds your things and can be moved. From the apartment save
    (just moved into the Small Brownstone, crate empty), real buttons and touches: (1) a chair in Pockets, A at the
    crate shows Open the Crate / Move the Crate, Open, tap the chair: it goes into the crate; (2) a full crate
    (capacity set to 1) refuses and the chair stays in Pockets; (3) take it out again, close, Move the Crate (the
    crate goes into Pockets), put it down from Pockets, A shows its menu, save; (4) load that save from power-off:
    the placed crate is back and no second crate is made at the old spot; (5) rent the Large Brownstone (Urbania
    Park sign): the old crate, packed by the game with the furniture, is taken out of the new crate's list and the
    new home has its crate. Shots: build/proofs/moving-crate-*.png."""
    mod = os.path.join(KIT, 'mods', 'moving-crate')
    rom, log = build('moving-crate', [mod])[:2]
    base = int(re.search(r'code mod moving-crate: .* at ([0-9a-f]{8})', log).group(1), 16)
    cnt = base + json.load(open(os.path.join(mod, 'code', 'build', 'patch.json')))['symbols']['moving_crate']
    work = tempfile.mkdtemp(prefix='urbz-proof-')
    load = json.load(open(os.path.join(KIT, 'verify', 'scripts', 'loadgame.json'))) + [['press', 'B', 6], ['wait', 60]]
    chair = [['poke', '0x0214188C=880000000000'], ['poke', '0x02141338=01'], ['wait', 20]]
    open_crate = [['hold', 'RIGHT'], ['wait', 70], ['release', 'RIGHT'], ['press', 'A', 6], ['wait', 60], ['shot', 'menu'],
                  ['press', 'A', 6], ['wait', 400], ['shot', 'open']]
    tap_pockets = [['touch', 29, 58, 4], ['wait', 4], ['touch', 29, 58, 4], ['wait', 60], ['shot', 'put-in']]

    def go(tag, script, start, extra=()):
        p = os.path.join(work, tag + '.json')
        json.dump(script, open(p, 'w'))
        out = run(VERIFY + ['ram', rom] + list(start) + ['--script', p, '--frames', '5'] + list(extra) +
                  sum((['--read', r] for r in CRATE_READS + ['0x%08X:28' % cnt]), []), timeout=1500)
        v = {l.split(' = ')[0].strip(): bytes.fromhex(l.split(' = ')[1].strip()) for l in out.splitlines() if ' = ' in l}
        ev = out.strip().splitlines()[-1].split('evidence: ')[-1]
        crate = [struct.unpack_from('<H', v['0x02141730:12'], 6 * i)[0] for i in range(min(2, v['0x02141328:2'][0]))]
        pockets = [struct.unpack_from('<H', v['0x0214188C:12'], 6 * i)[0] for i in range(min(2, v['0x02141338:1'][0]))]
        c = dict(zip(('moved', 'put_in', 'refused', 'spawned', 'kept_away', 'unpacked'),
                     struct.unpack_from('<6I', v['0x%08X:28' % cnt], 4)))
        return dict(crate=crate, pockets=pockets, area=struct.unpack('<I', v['0x02141FEC:4'])[0],
                    lot=v['0x02141230:2'][0], c=c, ev=ev)

    def keep(r, shot, name):
        for f in glob.glob(os.path.join(r['ev'], '*_%s.png' % shot)):
            shutil.copy(f, os.path.join(OUT, 'moving-crate-%s.png' % name))

    sav = ['--sav', APARTMENT]
    r1 = go('put-in', load + chair + open_crate + tap_pockets, sav)
    keep(r1, 'menu', 'menu'), keep(r1, 'put-in', 'put-in')
    full = [['poke', '0x02141730=880000000000'], ['poke', '0x02141328=0101']]
    r2 = go('full', load + chair + full + open_crate + tap_pockets, sav)
    moved_sav, state = os.path.join(work, 'moved.sav'), os.path.join(work, 'moved.dst')
    move = [['touch', 148, 58, 4], ['wait', 4], ['touch', 148, 58, 4], ['wait', 60], ['shot', 'took-out'],
            ['touch', 240, 76, 6], ['wait', 200], ['hold', 'LEFT'], ['wait', 15], ['release', 'LEFT'],
            ['press', 'A', 6], ['wait', 60], ['press', 'DOWN', 6], ['wait', 20], ['press', 'A', 6], ['wait', 250],
            ['shot', 'moved'], ['wait', 60], ['touch', 236, 166, 8], ['wait', 90], ['touch', 84, 75, 8], ['wait', 90],
            ['touch', 164, 36, 8], ['wait', 30], ['touch', 164, 36, 8], ['wait', 90], ['touch', 236, 166, 8], ['wait', 60],
            ['press', 'A', 6], ['wait', 200], ['shot', 'placed'], ['press', 'A', 6], ['wait', 60], ['shot', 'placed-menu'],
            ['press', 'B', 6], ['wait', 60]]
    move += json.load(open(os.path.join(KIT, 'verify', 'scripts', 'savegame.json')))
    p = os.path.join(work, 'move.json')
    json.dump(load + chair + open_crate + tap_pockets + move, open(p, 'w'))
    out = run(VERIFY + ['play', rom] + sav + ['--script', p, '--save', state, '--export-sav', moved_sav], timeout=1500)
    keep({'ev': out.strip().split('(screens in ')[-1].rstrip(')')}, 'moved', 'moved')
    keep({'ev': out.strip().split('(screens in ')[-1].rstrip(')')}, 'placed-menu', 'placed')
    r3 = go('move-read', [], ['--state', state])
    r4 = go('reload', load + [['wait', 60], ['shot', 'reloaded']], ['--sav', moved_sav])
    keep(r4, 'reloaded', 'reloaded')
    rent = [['press', 'B', 6], ['wait', 30], ['press', 'DOWN', 20], ['wait', 10], ['press', 'A', 6], ['wait', 90],
            ['press', 'A', 6], ['wait', 240], ['press', 'A', 6], ['wait', 320], ['press', 'B', 6], ['wait', 300],
            ['shot', 'new-home']]
    r5 = go('rent', rent, ['--state', state, '--goto', '19:1'])
    keep(r5, 'new-home', 'new-home')
    checks = [('put in', r1['crate'] == [136] and r1['pockets'] == [] and r1['c']['put_in'] == 1),
              ('full refuses', r2['crate'] == [136] and r2['pockets'] == [136] and r2['c']['refused'] >= 1),
              ('moved and placed', r3['c']['moved'] == 1 and r3['pockets'] == [136] and r3['crate'] == []),
              ('reload: placed crate kept, none made', r4['c']['kept_away'] == 1 and r4['c']['spawned'] == 0
               and 230 not in r4['pockets'] and r4['area'] == 22),
              ('new home', r5['area'] == 23 and r5['lot'] == 2 and 230 not in r5['crate'] and r5['c']['unpacked'] >= 1
               and r5['c']['spawned'] >= 2)]
    bad = [n for n, ok in checks if not ok]
    return not bad, ('put in: crate %s, Pockets %s; full: crate %s, Pockets %s; moved: Pockets %s, %s; reloaded: %s; '
                     'new home (area %d, lot %d): crate list %s, %s%s; build/proofs/moving-crate-*.png') % (
        r1['crate'], r1['pockets'], r2['crate'], r2['pockets'], r3['pockets'], r3['c'], r4['c'], r5['area'], r5['lot'],
        r5['crate'], r5['c'], '; FAILED: %s' % ', '.join(bad) if bad else '')


QZ_MAGIC = 0x515A4958                          # 'XIZQ': mods/quiz-xizzles' state
QZ_STRINGS = ([1197, 1198, 1199, 1200], [1177, 1179, None], [1182, 1178, 1186],   # per question and row; None = the
              [1181, 1183, 1187], [1192, 1188, 1189], [1190, 1191])               # mod's own shorter Nemesis line


def p_quiz_xizzles():
    """Quiz Xizzles (mods/quiz-xizzles): from power-on into Create-an-Urb's questions, every answer highlighted
    with Down, Back once. Each highlight asks the game for that answer's My Xizzles text (QZ_STRINGS) and draws it
    under the answers; the top screen is pixel for pixel the original's outside that box; the Xizzles the game
    then gives (My Xizzles bits) are the ones shown for the picked answers. build/proofs/quiz-xizzles.png."""
    from PIL import Image, ImageChops, ImageDraw
    rom = build('quiz-xizzles', [os.path.join(KIT, 'mods', 'quiz-xizzles')])[0]
    base = os.path.join(PROJ, 'base.nds')
    steps = json.load(open(os.path.join(KIT, 'verify', 'scripts', 'newgame.json')))
    steps = steps[:steps.index(['touch', 233, 165])]
    check, back = [['touch', 233, 165], ['wait', 220]], [['touch', 22, 165], ['wait', 220]]
    steps += [['touch', 233, 165], ['wait', 150]] + check
    shots, want = [], []

    def look(q, row, name=None):
        name = name or 'q%dr%d' % (q + 1, row)
        shots.append(name)
        if QZ_STRINGS[q][row]:
            want.append(QZ_STRINGS[q][row])
        return [['wait', 30], ['shot', name]]

    def walk(q):
        out = []
        for row in range(len(QZ_STRINGS[q])):
            out += ([['press', 'DOWN']] if row else []) + look(q, row)
        return out

    steps += walk(0) + [['press', 'UP']]
    want.append(QZ_STRINGS[0][2])
    steps += check + look(1, 0, 'q2first') + back + look(0, 0, 'back')
    steps += [['press', 'DOWN'], ['press', 'DOWN']]
    want.extend(QZ_STRINGS[0][1:3])
    for q in range(1, 6):
        steps += check + walk(q)
    steps += check + [['wait', 100], ['shot', 'result']]
    want.append(QZ_STRINGS[5][0])                 # the last confirm draws question 6 once more as it fades out
    tmp = tempfile.mkdtemp(prefix='urbz-proof-')
    p = os.path.join(tmp, 'quiz.json')
    json.dump(steps, open(p, 'w'))
    frames = str(sum(s[1] for s in steps if s[0] == 'wait') + 20 * len(steps))
    bits = '0x02141238:4'                        # the My Xizzles bit array
    evs = []
    for r in (rom, base):
        out = run(VERIFY + ['ram', r, '--script', p, '--read', bits] +
                  (['--read', '0x%08X:0x10000' % CODE_BASE] if r == rom else []))
        evs.append((out.strip().splitlines()[-1].split('evidence: ')[-1],
                    {l.split(' = ')[0]: bytes.fromhex(l.split(' = ')[1].strip()) for l in out.splitlines() if ' = ' in l}))
    mem = evs[0][1]['0x%08X:0x10000' % CODE_BASE]
    i = mem.find(struct.pack('<I', QZ_MAGIC))
    draws, end_tile = struct.unpack_from('<II', mem, i + 8)
    w = run(VERIFY + ['watch', rom, '--script', p, '--frames', '1', '--hook', 'exec:0x020A6D28'])
    got = []
    report = os.path.join(w.strip().splitlines()[-1].split('evidence: ')[-1], 'report.txt')
    for l in open(report).read().splitlines():
        h = l.split()                            # frame kind addr pc lr r0 value; lr in the code region: the mod
        if len(h) >= 7 and h[0].isdigit() and h[1] == 'exec' and int(h[4], 16) >= CODE_BASE:
            got.append(int(h[5], 16))
    box = (56, 152, 200, 192)
    ok, bad, seen = True, [], {}
    sheet = Image.new('RGB', (256 * 4, 204 * ((len(shots) + 3) // 4)), 'white')
    for k, name in enumerate(shots):
        a, o = [Image.open(glob.glob(os.path.join(e[0], '*_%s.png' % name))[0]).convert('RGB').crop((0, 0, 256, 192))
                for e in evs]
        diff = ImageChops.difference(a, o)
        inside = diff.crop(box).getbbox()
        ImageDraw.Draw(diff).rectangle((box[0], box[1], box[2] - 1, box[3] - 1), fill=(0, 0, 0))
        if not inside or diff.getbbox():
            bad.append(name)
        seen[name] = a.crop(box).tobytes()
        sheet.paste(a, (256 * (k % 4), 204 * (k // 4) + 12))
        ImageDraw.Draw(sheet).text((256 * (k % 4) + 4, 204 * (k // 4)), name, fill='black')
    sheet.save(os.path.join(OUT, 'quiz-xizzles.png'))
    _shot(evs[0][0], 'result', 'quiz-xizzles-result.png')
    distinct = len({v for n, v in seen.items() if n not in ('back', 'q2first')})
    given = int.from_bytes(evs[0][1][bits], 'little')
    base_given = int.from_bytes(evs[1][1][bits], 'little')
    picks = {22, 8, 9, 10, 12, 14, 24}           # cash, fence, bling, skate park, sharp as ice, gimme the cash,
                                                 # and Skater Dude, which every male Urb gets
    have = {n for n in range(32) if given >> n & 1}
    ok = (not bad and got == want and distinct == 18 and have == picks and given == base_given
          and seen['back'] == seen['q1r0'] and end_tile <= 0x15F and draws == len(want) + 1)
    return ok, ('texts asked %s; %d distinct boxes; shots wrong outside/inside the box: %s; draws %d, end tile 0x%x; '
                'Xizzles given %s (original %s); build/proofs/quiz-xizzles*.png' % (
                    'as expected' if got == want else 'got %s want %s' % (got, want), distinct, bad or 'none',
                    draws, end_tile, sorted(have), 'same' if given == base_given else hex(base_given)))


# ---- Any Romance (2026-11-27) ----------------------------------------------------------------------------
def p_any_romance():
    """Any Romance (mods/any-romance). Chats: for each choice (default, boys, girls, all, none) and each sex of the
    player, the test mod romance-probe runs the game's topic picker 3000 times for a man and for a woman: Flirt and
    Kiss come up exactly with the sex the choice says, and so does the extra relationship point (save flag 10).
    Create-a-Bod from power-on: a 6th row under Hair Color shows the choice, follows the Sim's sex until changed,
    changes with Left / Right, keeps a chosen value through a change of sex. A whole new game keeps it into the
    city; Options > Mods > Any Romance changes it with taps and L; after an in-game save and a boot from that save
    it is still there. Screens: build/proofs/any-romance.png, any-romance-loaded.png."""
    import urbz_verify as V
    from PIL import Image
    mod = os.path.join(KIT, 'mods', 'any-romance')
    probe = os.path.join(TESTS, 'mods', 'romance-probe')
    rom, log = build('any-romance', [mod, probe])[:2]
    sym = lambda name, folder, var: int(re.search(r'code mod %s: .* at ([0-9a-f]{8})' % name, log).group(1), 16) + \
        json.load(open(os.path.join(folder, 'code', 'build', 'patch.json')))['symbols'][var]
    ar = sym('any-romance', mod, 'any_romance')
    rp = sym('romance-probe', probe, 'romance_probe')
    errs = []

    # 1. chats
    men_women = (47, 48)                                    # Lincoln, Lottie Cash (the probe reads their sex)
    cases = [(like, me, who) for like in range(5) for me in (0, 1) for who in men_women]
    steps = [['wait', 60]]
    for n, (like, me, who) in enumerate(cases):
        steps += [['poke', '0x%08X=%02x' % (ar + 4, like)], ['poke', '0x02141144=%02x' % me],
                  ['poke', '0x%08X=%s' % (rp + 4, struct.pack('<II', who, 3000).hex())], ['wait', 40],
                  ['shot', 'c%d' % n]]
    res = V.run_child({'rom': os.path.abspath(rom), 'out': tempfile.mkdtemp(prefix='urbz-proof-'), 'tag': 'snap',
                       'poke': [], 'state': V.city_state(os.path.abspath(rom)), 'script': steps,
                       'snap': ['0x%08X:0x20' % rp]}, timeout=1200)
    sexes, seen = {}, 0
    for n, (name, files, *_) in enumerate(res['snaps']):
        like, me, who = cases[n]
        _, person, left, flirt, kiss, sex, rel, done = struct.unpack('<6IiI', open(files[0], 'rb').read())
        sexes[who] = sex
        want = [sex != me, sex == 0, sex == 1, True, False][like]
        seen += flirt + kiss
        if done != n + 1 or (flirt > 0) != want or (kiss > 0) != want or rel != (2 if want else 1):
            errs.append('chat like=%d me=%d person %d (sex %d): flirt %d kiss %d point %d, run %d' % (
                like, me, who, sex, flirt, kiss, rel, done))
    if len(res['snaps']) != len(cases) or sorted(sexes.values()) != [0, 1]:
        errs.append('expected %d cases with a man and a woman; got %d, sexes %s' % (len(cases), len(res['snaps']), sexes))

    # 2. Create-a-Bod -> city -> Mods page -> save
    newgame = json.load(open(os.path.join(KIT, 'verify', 'scripts', 'newgame.json')))
    intro = json.load(open(os.path.join(KIT, 'verify', 'scripts', 'intro.json')))[:-2] + [['wait', 120]]
    key = lambda k, n=1, w=20: [['press', k], ['wait', w]] * n
    tap = lambda x, y: [['touch', x, y, 8], ['wait', 60]]
    steps = intro + key('A') + key('START', 1, 60) + [['shot', 'default-male']] + \
        key('DOWN') + key('RIGHT', 1, 80) + [['shot', 'default-female']] + \
        key('DOWN', 4) + [['shot', 'female-row']] + key('RIGHT') + [['shot', 'female-girls']] + \
        key('RIGHT') + [['shot', 'female-all']] + key('RIGHT') + [['shot', 'female-none']] + \
        key('RIGHT') + [['shot', 'female-boys']] + \
        key('UP', 4) + key('LEFT', 1, 80) + [['shot', 'male-kept']] + key('DOWN', 4) + [['shot', 'male-row']]
    steps += newgame[newgame.index(['touch', 233, 165]):]
    steps += [['shot', 'in-city']] + tap(128, 180) + tap(61, 120) + tap(192, 28) + [['shot', 'page']] + \
        tap(132, 80) + [['shot', 'page-all']] + tap(86, 80) + [['shot', 'page-girls']] + \
        key('L', 1, 40) + [['shot', 'page-boys']] + tap(178, 80) + [['shot', 'page-none']] + \
        tap(226, 120) + tap(226, 120)
    steps += json.load(open(os.path.join(KIT, 'verify', 'scripts', 'savegame.json')))
    work = tempfile.mkdtemp(prefix='urbz-proof-')
    sav = os.path.join(work, 'ar.sav')
    res = V.run_child({'rom': os.path.abspath(rom), 'out': work, 'tag': 'snap', 'poke': [], 'script': steps,
                       'snap': ['0x%08X:6' % ar, '0x02141144:1'], 'export_sav': sav}, timeout=1500)
    got, shots = {}, {}
    for name, files, *_ in res['snaps']:
        a, g = (open(f, 'rb').read() for f in files)
        got[name] = (a[4], g[0])                           # (choice, the Sim's sex); 'create-a-bod' repeats
    want = {'default-male': (0, 0), 'default-female': (0, 1), 'female-row': (0, 1), 'female-girls': (2, 1),
            'female-all': (3, 1), 'female-none': (4, 1), 'female-boys': (1, 1), 'male-kept': (1, 0),
            'in-city': (1, 0), 'page': (1, 0), 'page-all': (3, 0), 'page-girls': (2, 0), 'page-boys': (1, 0),
            'page-none': (4, 0), 'saved': (4, 0)}
    errs += ['%s: (choice, sex) %s, expected %s' % (k, got.get(k), v) for k, v in want.items() if got.get(k) != v]
    for n in ('default-male', 'default-female', 'female-row', 'female-all', 'male-kept', 'male-row', 'page',
              'page-all', 'page-girls', 'page-none'):
        f = glob.glob(os.path.join(work, '*_%s.png' % n))
        if f:
            shots[n] = Image.open(f[0]).convert('RGB')
    if len(shots) == 10:
        sheet = Image.new('RGB', (256 * 5, 384 * 2), 'white')
        for i, im in enumerate(shots.values()):
            sheet.paste(im, (256 * (i % 5), 384 * (i // 5)))
        sheet.save(os.path.join(OUT, 'any-romance.png'))
    else:
        errs.append('screenshots missing')

    # 3. power off, load that save
    vals, ev = _ram_run(rom, sav, _load() + [['shot', 'loaded']], '0x%08X:6' % ar)
    loaded = vals['0x%08X:6' % ar][4]
    if loaded != 4:
        errs.append('after loading the save the choice is %d (expected 4, none)' % loaded)
    _shot(ev, 'loaded', 'any-romance-loaded.png')
    return not errs, ('%d chat cases x 3000 deals each as chosen (%d Flirt / Kiss dealt in all); Create-a-Bod row, '
                      'default by sex, kept into the city; Mods page taps and L; saved and loaded; '
                      'build/proofs/any-romance*.png' % (len(cases), seen)) if not errs else '; '.join(errs[:8])


# ---- Bead List (2026-11-27) --------------------------------------------------------------------------------
BEAD_MAGIC = 0x44414542                        # 'BEAD': mods/bead-list/code/main.c
SPOT_BITS = '0x02141B5C:8'                     # spot_found_bits


def _hidden_bead_spots():
    """{search spot number: [areas]} of every area record of type 26 that gives a Bead (+0x0E = 1), from the game."""
    import urbz_anims as A
    arm9, out = A.arm9(), {}
    for area in range(80):
        d = A.asset(struct.unpack_from('<I', arm9, 0x020C87E0 + area * 0x14 + 8 - 0x02000000)[0] - 1)
        H = struct.unpack_from('<H', d, 0)[0]
        for s in range(d[H]):
            so = struct.unpack_from('<H', d, H + 8 + 8 * s)[0]
            for k in range(struct.unpack_from('<H', d, so + 8)[0]):
                go = so + 8 + struct.unpack_from('<H', d, so + 10 + 2 * k)[0]
                n = struct.unpack_from('<H', d, go)[0]
                p = (go + 2 + n + 3) & ~3
                for size in d[go + 2:go + 2 + n]:
                    if struct.unpack_from('<H', d, p)[0] == 26 and d[p + 0x0E] == 1:
                        out.setdefault(d[p + 0x0A], []).append(area)
                    p += size
    return out


def p_bead_list():
    """Bead List (mods/bead-list). Its table holds exactly the game's hidden Beads (every type-26 record with the
    Bead byte). Then with real inputs: on Salty's Riverboat (the area loaded with the harness' pokes, the Sim put
    at the ramp) A searches it: search spot 46's bit is set. Options > Mods > Bead List: 1 found, one page; a tap
    on the Beads shows all (7 pages), page 3 has the ramp in yellow and the rest in grey. Save, power off, load:
    still found and the "All" view kept. build/proofs/bead-list-*.png."""
    from PIL import Image
    src = open(os.path.join(KIT, 'mods', 'bead-list', 'code', 'main.c'), encoding='utf-8').read()
    table = [int(v) for v in re.findall(r'\{ (\d+), "', src)]
    spots = _hidden_bead_spots()
    same = sorted(table) == sorted(spots)
    rom = build('bead-list', [os.path.join(KIT, 'mods', 'bead-list')])[0]
    work = tempfile.mkdtemp(prefix='urbz-proof-')

    def script(name, steps):
        p = os.path.join(work, name + '.json')
        json.dump(steps, open(p, 'w'))
        return p

    arrive = [['press', 'B', 4], ['wait', 60]] + _area_goto(12) + [['press', 'B', 4], ['wait', 60]]
    r = ram(rom, 1, WORLD, '0x02121AF0:4', script=script('arrive', arrive), start=('--from', 'lobby'))
    world, e = r[WORLD], struct.unpack('<I', r['0x02121AF0:4'])[0]
    while e and struct.unpack_from('<H', world, e + 8 - 0x02100000)[0] != 0:
        e = struct.unpack_from('<I', world, e - 0x02100000)[0]
    pos = struct.pack('<iiii', 345 << 16, 563 << 16, 345 << 16, 563 << 16).hex()
    search = [['poke', '0x%08X=%s' % (e + 0x18, pos)], ['poke', '0x%08X=00' % (e + 0x12)], ['wait', 60],
              ['press', 'A', 6], ['wait', 135], ['shot', 'got'], ['press', 'A', 6], ['wait', 60],
              ['press', 'B', 6], ['wait', 60]]
    open_page = [['touch', 128, 180, 8], ['wait', 60], ['touch', 61, 120, 8], ['wait', 60],
                 ['touch', 64, 28, 8], ['wait', 60]]
    beads, nxt = ['touch', 40, 114, 8], ['touch', 100, 114, 8]
    view = open_page + [['shot', 'found'], beads, ['wait', 40], nxt, ['wait', 40], nxt, ['wait', 40], ['shot', 'all3']]
    _, addr = find_magic(rom, 1, BEAD_MAGIC, 8)
    mine = '0x%08X:8' % addr
    # run 1: search, look at the page, leave it, save
    sav = play_export(rom, 'bead-list', ['--from', 'lobby'], script(
        'save', arrive + search + open_page + [beads, ['wait', 40], ['touch', 226, 120, 8], ['wait', 60]]
        + json.load(open(SAVEGAME))))
    r = ram(rom, 1, SPOT_BITS, mine, script=script('look', arrive + search + view), start=('--from', 'lobby'))
    bits = struct.unpack('<Q', r[SPOT_BITS])[0]
    all_view = list(r[mine][4:8])
    r1 = ram(rom, 1, mine, script=script('look1', arrive + search + open_page), start=('--from', 'lobby'))
    found_view = list(r1[mine][4:8])
    # the page's colours: line 3 (the ramp) yellow, line 1 grey
    ev = _ram_run(rom, sav, json.load(open(LOADGAME)) + [['press', 'B', 6], ['wait', 60]] + open_page
                  + [['shot', 'loaded'], nxt, ['wait', 40], nxt, ['wait', 40], ['shot', 'page3']], SPOT_BITS, mine)
    vals, folder = ev
    kept = struct.unpack('<Q', vals[SPOT_BITS])[0]
    loaded_view = list(vals[mine][4:8])
    _shot(folder, 'page3', 'bead-list-all.png')
    img = Image.open(os.path.join(OUT, 'bead-list-all.png')).convert('RGB')

    def colours(line):
        crop = img.crop((20, 192 + 28 + 16 * line, 180, 192 + 28 + 16 * line + 12))
        px = [crop.getpixel((x, y)) for y in range(crop.height) for x in range(crop.width)]
        return (sum(1 for r_, g, b in px if r_ > 200 and g > 200 and b < 90),
                sum(1 for r_, g, b in px if 110 < r_ < 190 and b > r_ + 15 and b > g + 15))

    grey, ramp = colours(0), colours(2)
    ok = (same and bits == 1 << 46 and found_view == [0, 0, 1, 1] and all_view == [1, 2, 1, 7] and kept == bits
          and loaded_view == [1, 2, 1, 7] and grey[0] == 0 and grey[1] > 20 and ramp[0] > 20)
    return ok, ('table = every hidden Bead of the game (%d): %s; bits after A at the ramp %x; page (all, page, found, pages) '
                'found %s, all %s, after save + load %s (bits %x); yellow/grey pixels: a missing line %s, the ramp %s' % (
                    len(spots), same, bits, found_view, all_view, loaded_view, kept, grey, ramp))


PROOFS = [('vanilla', p_vanilla), ('clock-speed', p_clock_speed), ('hooks-wrap-call', p_hooks_wrap_call),
          ('hooks-thumb', p_hooks_thumb), ('hooks-jump', p_hooks_jump), ('relayout', p_relayout),
          ('needs-decay', p_needs_decay), ('action-effect', p_action_effect), ('lz77', p_lz77_repack),
          ('npc-schedule', p_npc_schedule_hook), ('save-edit', p_save_edit), ('lobby-goto', p_lobby_goto), ('text-accents', p_text_accents),
          ('grow-neighbour', p_grow_neighbour_pair), ('catalog-price', p_catalog_price),
          ('png-sheets', p_png_sheets_roundtrip), ('rom-grow', p_rom_grow), ('import-render', p_import_render), ('import-furniture', p_import_furniture), ('import-pet', p_import_pet), ('pet-walk', p_pet_walk), ('pets-persist', p_pets_persist), ('pets-icons', p_pets_icons), ('pets-menu', p_pets_menu), ('pets-life', p_pets_life), ('pets-needs', p_pets_needs), ('pets-shop', p_pets_shop), ('import-melonds', p_import_melonds), ('object-row', p_object_row),
          ('toggle-call', p_toggle_call), ('toggle-data', p_toggle_data),
          ('save-block', p_save_block), ('switch-persist', p_switch_persist),
          ('mods-page', p_mods_page), ('npc-life-days', p_npc_life_days),
          ('npc-life-stays', p_npc_life_stays), ('npc-life-visit', p_npc_life_visit), ('npc-use-object', p_npc_use_object), ('npc-act', p_npc_act),
          ('npc-act-release', p_npc_act_release), ('npc-act-eat', p_npc_act_eat), ('npc-body-prototype', p_npc_body_prototype),
          ('npc-anims', p_npc_anims), ('npc-life-off', p_npc_life_off),
          ('npc-life-reload', p_npc_life_reload), ('npc-life-page', p_npc_life_page), ('pet-place', p_pet_place), ('objects-new', p_objects_new), ('pets-data', p_pets_data), ('pets-art', p_pets_art), ('mods-split', p_mods_split),
          ('pets-beds', p_pets_beds), ('pets-move', p_pets_move), ('pets-page', p_pets_page),
          ('strays-appear', p_strays_appear), ('strays-trust', p_strays_trust), ('pets-stall', p_pets_stall), ('pets-colours', p_pets_colours), ('pets-night', p_pets_night), ('pets-come-back', p_pets_come_back), ('pets-not-yours', p_pets_not_yours), ('pets-play', p_pets_play),
          ('melonds', p_melonds), ('pets-gate', p_pets_gate), ('pets-gate2', p_pets_gate2),
          ('npc-seat-turns', p_npc_seat_turns), ('npc-look', p_npc_look), ('npc-poses', p_npc_poses), ('npc-pose-gallery', p_npc_pose_gallery), ('npc-new-seats', p_npc_new_seats), ('npc-testplay', p_npc_testplay), ('furniture-quality', p_furniture_quality), ('furniture-actions', p_furniture_actions), ('furniture-melonds', p_furniture_melonds), ('phone-screen', p_phone_screen), ('cellphone', p_cellphone), ('cellphone-alone', p_cellphone_alone), ('pay-phone', p_pay_phone), ('auto-interact', p_auto_interact),('max-needs', p_max_needs), ('fix-stuck-leaving', p_fix_stuck_leaving), ('fix-trash', p_fix_trash), ('fix-trash-sold', p_fix_trash_sold), ('fix-trash-goal', p_fix_trash_goal), ('urbz-rom-only', p_urbz_rom_only), ('save-without-mod', p_save_without_mod), ('game-intact', p_game_intact), ('walk-style', p_walk_style), ('friendly-topics', p_friendly_topics), ('better-chat', p_better_chat), ('better-chat-four', p_better_chat_four), ('quick-start', p_quick_start), ('quiz-xizzles', p_quiz_xizzles), ('moving-crate', p_moving_crate), ('any-romance', p_any_romance), ('bead-list', p_bead_list), ('magic-lamp-room', p_magic_lamp_room)]


def main(argv):
    if argv and argv[0] in ('-h', '--help'):
        print(__doc__)
        return
    if argv and argv[0] == '--list':
        print('\n'.join(n for n, _ in PROOFS))
        return
    sel = [(n, f) for n, f in PROOFS if not argv or n in argv]
    bad = skipped = 0
    for n, f in sel:
        try:
            ok, detail = f()
        except Exception as e:                      # report and carry on
            ok, detail = False, 'error: %s' % str(e).splitlines()[0][:300]
        if ok is None:                              # needs something this machine doesn't have
            skipped += 1
            print('%-16s SKIP  %s' % (n, detail), flush=True)
            continue
        bad += not ok
        print('%-16s %s  %s' % (n, 'PASS' if ok else 'FAIL', detail), flush=True)
    print('%d/%d passed%s' % (len(sel) - bad - skipped, len(sel) - skipped,
                              ', %d skipped' % skipped if skipped else ''))
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    main(sys.argv[1:])
