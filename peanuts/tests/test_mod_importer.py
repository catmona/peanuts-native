"""ModImporter's layout normalizer (Atmosphere / Yuzu-Eden "load" / bare), plain-Java javac/java, same pattern as test_runtime_shader_map.py."""
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SRCS = [
    REPO / 'android/app/src/main/java/dev/peanuts/mods/ModStore.java',
    REPO / 'android/app/src/main/java/dev/peanuts/mods/ModImporter.java',
]


@unittest.skipUnless(shutil.which('javac') and shutil.which('java'), 'no JDK')
class ModImporterTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='mod_importer_')
        cls.root = Path(cls.tmp.name)
        cls.classes = cls.root / 'classes'
        cls.classes.mkdir()
        runner = cls.root / 'ModImporterTest.java'
        runner.write_text('''package dev.peanuts.mods;
import java.io.File;
public final class ModImporterTest {
    public static void main(String[] args) throws Exception {
        File staging = new File(args[0]);
        File modsRoot = new File(args[1]);
        String titleId = args[2];
        String displayName = args[3];
        String replace = args.length > 4 && !args[4].equals("-") ? args[4] : null;
        boolean fail = args.length > 5 && args[5].equals("fail");   // the progress callback throws once the copy has started: an import that ends in the middle
        ModImporter.Progress progress = fail ? (done, total, name) -> { throw new IllegalStateException("boom"); } : null;
        boolean msg = args.length > 6 && args[6].equals("msg");   // print the sentence the player reads at the end
        if (args.length > 6 && !msg) {
            ModStore.Mod same = ModImporter.sameNameMod(staging, modsRoot, titleId, displayName);
            System.out.println("same: " + (same == null ? "none" : same.dir.getName()));
            return;
        }
        ModImporter.Result r = ModImporter.importFrom(staging, modsRoot, titleId, displayName, null, replace, progress);
        if (msg) { System.out.println(r.message()); return; }
        if (!r.ok) { System.out.println("error: " + r.error); return; }
        System.out.println("ok: " + r.modName + " " + r.kind + (r.replacedFolder != null ? " replaced " + r.replacedFolder : ""));
    }
}
''');
        subprocess.run(['javac', '-d', str(cls.classes)] + [str(s) for s in SRCS] + [str(runner)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        self.staging = Path(tempfile.mkdtemp(dir=self.root, prefix='staging_'))
        self.mods_root = Path(tempfile.mkdtemp(dir=self.root, prefix='mods_'))
        self.title = '0100000000000000'

    def run_import(self, name='My Mod', replace='-', mode='normal', extra=()):
        r = subprocess.run(['java', '-cp', str(self.classes), 'dev.peanuts.mods.ModImporterTest',
                             str(self.staging), str(self.mods_root), self.title, name, replace, mode, *extra],
                            check=True, capture_output=True, text=True)
        return r.stdout.strip()

    def write(self, rel, content=b'x'):
        p = self.staging / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(content)

    def mod_dir(self, name):
        return self.mods_root / name   # the mods root is per game now (<game home>/mods, no title-ID level)

    # ---- bare layout ----
    def test_bare_romfs_only_is_a_files_mod(self):
        self.write('romfs/Model/retexture.bntx')
        out = self.run_import()
        self.assertEqual(out, 'ok: My Mod files')
        self.assertTrue((self.mod_dir('My Mod') / 'romfs' / 'Model' / 'retexture.bntx').is_file())

    def test_bare_exefs_makes_it_a_code_mod(self):
        self.write('romfs/text.txt')
        self.write('exefs/subsdk1')
        out = self.run_import()
        self.assertEqual(out, 'ok: My Mod code')
        self.assertTrue((self.mod_dir('My Mod') / 'exefs' / 'subsdk1').is_file())
        self.assertTrue((self.mod_dir('My Mod') / 'romfs' / 'text.txt').is_file())

    def test_bare_cheats_only(self):
        self.write('cheats/01020304AABBCCDD.txt', b'[Cheat]\n04000000 00000000 00000000\n')
        out = self.run_import()
        self.assertEqual(out, 'ok: My Mod files')
        self.assertTrue((self.mod_dir('My Mod') / 'cheats' / '01020304AABBCCDD.txt').is_file())

    # ---- Yuzu/Eden "load" layout: a single wrapper folder holding romfs/exefs ----
    def test_load_layout_single_wrapper_uses_its_name(self):
        self.write('CTGP-DX/romfs/Course/new_course.szs')
        out = self.run_import('ignored')
        self.assertEqual(out, 'ok: CTGP-DX files')
        self.assertTrue((self.mod_dir('CTGP-DX') / 'romfs' / 'Course' / 'new_course.szs').is_file())

    def test_load_layout_with_exefs_is_code(self):
        self.write('RaceMod/romfs/x.bin')
        self.write('RaceMod/exefs/subsdk0')
        out = self.run_import()
        self.assertEqual(out, 'ok: RaceMod code')

    # ---- Atmosphere layout ----
    def test_atmosphere_matching_title_id(self):
        tid = self.title
        self.write(f'atmosphere/contents/{tid}/romfs/Pack01/data.arc')
        self.write(f'atmosphere/exefs_patches/anti_desync/1.ips')
        out = self.run_import('CTGP-DX')
        self.assertEqual(out, 'ok: CTGP-DX code')
        self.assertTrue((self.mod_dir('CTGP-DX') / 'romfs' / 'Pack01' / 'data.arc').is_file())
        self.assertTrue((self.mod_dir('CTGP-DX') / 'exefs_patches' / 'anti_desync' / '1.ips').is_file())

    def test_atmosphere_mismatched_title_id_is_rejected(self):
        self.write('atmosphere/contents/0100000000000099/romfs/x.bin')
        out = self.run_import()
        self.assertTrue(out.startswith('error: '))
        self.assertIn('0100000000000099', out)
        self.assertFalse(self.mod_dir('My Mod').exists())

    def test_atmosphere_case_insensitive_title_id_match(self):
        self.write(f'atmosphere/contents/{self.title.lower()}/romfs/x.bin')
        out = self.run_import()
        self.assertEqual(out, 'ok: My Mod files')

    # ---- an add-on's files (#633): the add-on's title ID is the game's + 0x1000, its index in the last three digits ----
    def test_a_folder_named_after_an_add_on_is_that_add_ons_files(self):
        self.title = '010055D009F78000'
        self.write('010055D009F79002/romfs/Data/outfit.bin')   # the "load" layout, wrapped in the add-on's title ID
        out = self.run_import('Outfits')
        self.assertEqual(out, 'ok: Outfits files')
        self.assertTrue((self.mod_dir('Outfits') / 'aoc' / '2' / 'romfs' / 'Data' / 'outfit.bin').is_file())
        self.assertFalse((self.mod_dir('Outfits') / 'romfs').exists())   # never over the game's own files

    def test_an_add_on_named_folder_without_romfs_is_still_a_mod_folder(self):
        self.title = '010055D009F78000'
        self.write('010055D009F79002/exefs/main.pchtxt', b'@nsobid-00\n')   # named like an add-on, but holds code, not add-on files
        self.assertEqual(self.run_import(), 'ok: 010055D009F79002 code')

    def test_atmosphere_game_and_add_on_folders_both_go_in(self):
        self.title = '010055D009F78000'
        self.write('atmosphere/contents/010055D009F78000/romfs/a.bin')
        self.write('atmosphere/contents/010055d009f79001/romfs/b.bin')
        self.write('atmosphere/contents/0100AAAA00001001/romfs/c.bin')   # another game's add-on: left out
        self.assertEqual(self.run_import(), 'ok: My Mod files')
        self.assertTrue((self.mod_dir('My Mod') / 'romfs' / 'a.bin').is_file())
        self.assertTrue((self.mod_dir('My Mod') / 'aoc' / '1' / 'romfs' / 'b.bin').is_file())
        self.assertEqual(sorted(p.name for p in (self.mod_dir('My Mod') / 'aoc').iterdir()), ['1'])

    # ---- Ryujinx layout: mods/contents/<title ID>/<mod name>/ (how emulator builds of .pchtxt mods are zipped) ----
    def test_ryujinx_layout_takes_the_mod_folder_and_its_name(self):
        self.write(f'mods/contents/{self.title}/60 FPS/exefs/speedfix_main.pchtxt', b'@nsobid-00\n')
        self.write(f'mods/contents/{self.title}/60 FPS/romfs/Pack/a.pack')
        self.assertEqual(self.run_import('zip name'), 'ok: 60 FPS code')
        self.assertTrue((self.mod_dir('60 FPS') / 'exefs' / 'speedfix_main.pchtxt').is_file())
        self.assertTrue((self.mod_dir('60 FPS') / 'romfs' / 'Pack' / 'a.pack').is_file())

    def test_ryujinx_layout_for_another_game_is_refused(self):
        self.write('mods/contents/0100000000000099/Other/romfs/x.bin')
        out = self.run_import()
        self.assertTrue(out.startswith('error: ') and '0100000000000099' in out, out)

    def test_ryujinx_layout_add_on_folder_is_that_add_ons_files(self):
        self.title = '010055D009F78000'
        self.write('mods/contents/010055D009F78000/Outfits/romfs/a.bin')
        self.write('mods/contents/010055d009f79002/Outfits/romfs/Data/outfit.bin')   # an add-on's title ID: game's + 0x1000, index 2
        self.write('mods/contents/0100AAAA00001001/Other/romfs/c.bin')                 # another game's add-on: left out
        self.assertEqual(self.run_import(), 'ok: Outfits files')
        self.assertTrue((self.mod_dir('Outfits') / 'romfs' / 'a.bin').is_file())
        self.assertTrue((self.mod_dir('Outfits') / 'aoc' / '2' / 'romfs' / 'Data' / 'outfit.bin').is_file())
        self.assertEqual(sorted(p.name for p in (self.mod_dir('Outfits') / 'aoc').iterdir()), ['2'])

    def test_ryujinx_layout_add_on_alone_is_not_another_games_mod(self):
        self.title = '010055D009F78000'
        self.write('mods/contents/010055D009F79001/Costumes/romfs/x.bin')
        self.assertEqual(self.run_import('zip name'), 'ok: Costumes files')
        self.assertTrue((self.mod_dir('Costumes') / 'aoc' / '1' / 'romfs' / 'x.bin').is_file())
        self.assertFalse((self.mod_dir('Costumes') / 'romfs').exists())

    # ---- nothing recognizable ----
    def test_nothing_recognizable_is_an_error_not_an_empty_mod(self):
        self.write('readme.txt', b'just docs')
        out = self.run_import()
        self.assertTrue(out.startswith('error: '))
        self.assertFalse(self.mod_dir('My Mod').exists())

    # ---- name collision ----
    def test_name_collision_gets_a_suffix(self):
        self.write('romfs/a.bin')
        self.run_import('Dupe')
        # a second, unrelated staging folder importing under the same requested name
        staging2 = Path(tempfile.mkdtemp(dir=self.root, prefix='staging2_'))
        (staging2 / 'romfs').mkdir()
        (staging2 / 'romfs' / 'b.bin').write_bytes(b'y')
        r = subprocess.run(['java', '-cp', str(self.classes), 'dev.peanuts.mods.ModImporterTest',
                             str(staging2), str(self.mods_root), self.title, 'Dupe'],
                            check=True, capture_output=True, text=True)
        self.assertEqual(r.stdout.strip(), 'ok: Dupe (2) files')

    # ---- replacing an installed mod of the same name ----
    def manifest(self, folder):
        return json.loads((self.mod_dir(folder) / 'mod.json').read_text(encoding='utf-8'))

    def set_manifest(self, folder, **kv):
        m = self.manifest(folder)
        m.update(kv)
        (self.mod_dir(folder) / 'mod.json').write_text(json.dumps(m), encoding='utf-8')

    def fresh_staging(self, files):
        self.staging = Path(tempfile.mkdtemp(dir=self.root, prefix='staging_'))
        for rel, content in files.items():
            self.write(rel, content)

    def folders(self):
        return sorted(p.name for p in self.mods_root.iterdir())

    def install_old(self):
        """Three mods; Mid is the second and switched off"""
        for n in ('First', 'Mid', 'Last'):
            self.fresh_staging({'romfs/old.bin': b'old'})
            self.assertEqual(self.run_import(n), f'ok: {n} files')
        self.set_manifest('Mid', enabled=False)
        self.assertEqual(self.manifest('Mid')['order'], 1)

    def test_same_name_mod_is_found_even_with_other_letters(self):
        self.install_old()
        self.fresh_staging({'romfs/new.bin': b'new'})
        self.assertEqual(self.run_import('mid', extra=['q']), 'same: Mid')
        self.assertEqual(self.run_import('Other', extra=['q']), 'same: none')

    def test_replace_keeps_folder_order_and_switch_and_takes_new_files(self):
        self.install_old()
        self.fresh_staging({'romfs/new.bin': b'new', 'exefs/subsdk1': b'code'})
        self.assertEqual(self.run_import('Mid', replace='Mid'), 'ok: Mid code replaced Mid')
        m = self.manifest('Mid')
        self.assertEqual((m['order'], m['enabled'], m['kind']), (1, False, 'code'))
        self.assertTrue((self.mod_dir('Mid') / 'romfs' / 'new.bin').is_file())
        self.assertTrue((self.mod_dir('Mid') / 'exefs' / 'subsdk1').is_file())
        self.assertFalse((self.mod_dir('Mid') / 'romfs' / 'old.bin').exists())   # the old files are gone, not merged
        self.assertEqual(self.folders(), ['First', 'Last', 'Mid'])   # no copy left beside
        self.assertEqual(self.manifest('First')['order'], 0)
        self.assertEqual(self.manifest('Last')['order'], 2)

    def test_replace_takes_the_version_of_the_import(self):
        self.install_old()
        self.set_manifest('Mid', version='1.0')
        self.fresh_staging({'romfs/new.bin': b'new'})
        self.run_import('Mid', replace='Mid')
        self.assertEqual(self.manifest('Mid').get('version', ''), '')   # an import carries no version: the old one's is not kept

    def test_failed_replace_leaves_the_old_mod(self):
        self.install_old()
        self.fresh_staging({'romfs/new.bin': b'new'})
        out = self.run_import('Mid', replace='Mid', mode='fail')
        self.assertTrue(out.startswith('error: '), out)
        self.assertTrue((self.mod_dir('Mid') / 'romfs' / 'old.bin').is_file())
        self.assertFalse((self.mod_dir('Mid') / 'romfs' / 'new.bin').exists())
        m = self.manifest('Mid')
        self.assertEqual((m['order'], m['enabled']), (1, False))
        self.assertEqual(self.folders(), ['First', 'Last', 'Mid'])   # the half-written copy is taken away

    def test_replace_of_a_mod_that_is_gone_changes_nothing(self):
        self.install_old()
        self.fresh_staging({'romfs/new.bin': b'new'})
        out = self.run_import('Gone', replace='Gone')
        self.assertTrue(out.startswith('error: '), out)
        self.assertEqual(self.folders(), ['First', 'Last', 'Mid'])

    def test_replace_does_not_touch_variant_packs(self):
        self.install_old()
        pack = self.root / 'packs' / (self.title + '-mod-abcdef0123456789') / 'pack.tsv'
        pack.parent.mkdir(parents=True)
        pack.write_text('x')
        self.fresh_staging({'romfs/new.bin': b'new'})
        self.run_import('Mid', replace='Mid')
        self.assertTrue(pack.is_file())   # the importer knows nothing of packs: no sweep on a replace

    # davdxpx's review of #1241: the sentence said a replaced code mod's build "starts by itself" when the mod is switched off and none starts
    def test_replaced_code_mod_that_is_off_says_no_build_starts(self):
        self.install_old()   # Mid is off
        self.fresh_staging({'exefs/subsdk1': b'code'})
        out = self.run_import('Mid', replace='Mid', extra=['msg'])
        self.assertTrue(out.startswith('Replaced Mid. It keeps its place in the list and its switch.'), out)
        self.assertIn('switched off, so no build starts', out)
        self.assertNotIn('starts by itself', out)

    def test_replaced_code_mod_that_is_on_says_its_build_starts(self):
        self.install_old()   # First is on
        self.fresh_staging({'exefs/subsdk1': b'code'})
        out = self.run_import('First', replace='First', extra=['msg'])
        self.assertTrue(out.startswith('Replaced First.'), out)
        self.assertIn('which starts by itself', out)

    def test_new_code_mod_says_its_build_starts_and_a_files_mod_says_nothing_of_a_build(self):
        self.fresh_staging({'exefs/subsdk1': b'code'})
        out = self.run_import('Coder', extra=['msg'])
        self.assertTrue(out.startswith("Installed Coder. It is on from the game's next start."), out)
        self.assertIn('which starts by itself', out)
        self.fresh_staging({'romfs/a.bin': b'a'})
        self.assertEqual(self.run_import('Plain', extra=['msg']), "Installed Plain. It is on from the game's next start.")

    def test_add_as_another_is_unchanged_next_to_a_same_named_mod(self):
        self.install_old()
        self.fresh_staging({'romfs/new.bin': b'new'})
        self.assertEqual(self.run_import('Mid'), 'ok: Mid (2) files')
        self.assertTrue((self.mod_dir('Mid') / 'romfs' / 'old.bin').is_file())
        self.assertEqual(self.manifest('Mid (2)')['order'], 3)
        self.assertTrue(self.manifest('Mid (2)')['enabled'])


if __name__ == '__main__':
    unittest.main()
