"""ModInputs + ModdedBuild.variantProblem: a code mod's exefs / exefs_patches changed in place since the build with mods makes the variant "not ready"
(the variant's id holds only folder name, version and place of each mod). Same javac/java pattern as test_modded_build.py; no game files, no device."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
JAVA = REPO / 'android/app/src/main/java/dev/peanuts'
SOURCES = [JAVA / 'mods/ModStore.java', JAVA / 'build/ModBuild.java', JAVA / 'build/ModdedBuild.java', JAVA / 'build/ModInputs.java']

RUNNER = '''package dev.peanuts.build;
import java.io.File;
public final class ModInputsTest {
    public static void main(String[] a) throws Exception {
        File pack = new File(a[1]);
        switch (a[0]) {
            case "record": ModInputs.write(pack, ModInputs.take(a[2])); break;   // a[2]: the rewrite step's extra arguments, one token per line
            case "problem": { String p = ModdedBuild.variantProblem(pack); System.out.println(p == null ? "READY" : p); break; }
            default: throw new IllegalArgumentException(a[0]);
        }
    }
}
'''


@unittest.skipUnless(shutil.which('javac') and shutil.which('java'), 'no JDK')
class ModInputsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='mod_inputs_')
        cls.root = Path(cls.tmp.name)
        cls.classes = cls.root / 'classes'
        cls.classes.mkdir()
        runner = cls.root / 'ModInputsTest.java'
        runner.write_text(RUNNER)
        subprocess.run(['javac', '-d', str(cls.classes), *map(str, SOURCES), str(runner)], check=True, capture_output=True, text=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        self.work = Path(tempfile.mkdtemp(dir=self.root, prefix='w_'))
        self.pack = self.work / 'pack'
        self.pack.mkdir()
        (self.pack / 'pack.tsv').write_text('format\t1\nmodules\tmain subsdk0\n')
        for m in ('main', 'subsdk0'):
            (self.pack / f'{m}.patched.bin').write_bytes(b'x')
            (self.pack / f'{m}.android.key').write_text('k')
        self.mod = self.work / 'mods' / 'Lumi'
        (self.mod / 'exefs').mkdir(parents=True)
        (self.mod / 'exefs' / 'main').write_bytes(b'MAIN-1' * 100)
        (self.mod / 'exefs_patches' / 'set1').mkdir(parents=True)
        (self.mod / 'exefs_patches' / 'set1' / 'abc.ips').write_bytes(b'PATCH-1')
        (self.mod / 'romfs').mkdir()
        (self.mod / 'romfs' / 'a.bin').write_bytes(b'R1')
        (self.mod / 'cheats').mkdir()
        (self.mod / 'cheats' / 'c.txt').write_bytes(b'C1')
        self.args = '\n'.join(['--modules', 'main,subsdk0', '--mod-exefs', f'main={self.mod / "exefs" / "main"}',
                               '--mod-patches', f'main={self.mod / "exefs_patches" / "set1"}'])

    def java(self, *args):
        r = subprocess.run(['java', '-cp', str(self.classes), 'dev.peanuts.build.ModInputsTest', *args], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout.strip()

    def built(self):
        self.java('record', str(self.pack), self.args)

    def rewrite(self, path, data, same_time=False):
        st = path.stat()
        path.write_bytes(data)
        if same_time: os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
        else: os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))

    def test_unchanged_mods_are_ready(self):
        self.built()
        self.assertTrue((self.pack / '.mod-inputs.tsv').is_file())
        self.assertEqual(self.java('problem', str(self.pack)), 'READY')

    def test_changed_exefs_module_is_not_ready_with_the_reason(self):
        self.built()
        self.rewrite(self.mod / 'exefs' / 'main', b'MAIN-2' * 100)
        self.assertEqual(self.java('problem', str(self.pack)), 'a mod changed since its build: Lumi (exefs/main)')

    def test_same_size_other_bytes_with_a_new_time_is_hashed_and_found(self):
        self.built()
        self.rewrite(self.mod / 'exefs' / 'main', b'MAIN-2' * 100)   # same size, newer time: hashed, differs
        self.assertIn('a mod changed since its build: Lumi', self.java('problem', str(self.pack)))

    def test_same_bytes_copied_over_do_not_cause_a_build(self):
        self.built()
        self.rewrite(self.mod / 'exefs' / 'main', b'MAIN-1' * 100)   # newer time, same bytes
        self.assertEqual(self.java('problem', str(self.pack)), 'READY')

    def record_row(self, path):
        for line in (self.pack / '.mod-inputs.tsv').read_text().splitlines():
            c = line.split('	')
            if c[0] == 'file' and c[1] == str(path): return c
        self.fail(f'no row for {path}')

    def test_same_bytes_copied_over_take_the_new_time_into_the_record(self):
        # davdxpx's review of #1241: the record kept the old time, so every start and every Mods row hashed the file again
        self.built()
        main = self.mod / 'exefs' / 'main'
        before = self.record_row(main)
        self.rewrite(main, b'MAIN-1' * 100)   # newer time, same bytes
        self.assertEqual(self.java('problem', str(self.pack)), 'READY')
        after = self.record_row(main)
        self.assertEqual(after[3], str(main.stat().st_mtime_ns // 1_000_000))   # File.lastModified: ms
        self.assertNotEqual(after[3], before[3])
        self.assertEqual((after[2], after[4]), (before[2], before[4]))   # size and hash as they were
        self.assertEqual(sorted(p.name for p in self.pack.iterdir() if p.name.startswith('.mod-inputs')), ['.mod-inputs.tsv'])   # no temp file left
        self.assertEqual(self.java('problem', str(self.pack)), 'READY')
        self.rewrite(main, b'MAIN-2' * 100)   # a real change after the refresh is still found
        self.assertEqual(self.java('problem', str(self.pack)), 'a mod changed since its build: Lumi (exefs/main)')

    def test_a_changed_file_leaves_the_record_as_it_was(self):
        self.built()
        rec = (self.pack / '.mod-inputs.tsv').read_text()
        self.rewrite(self.mod / 'exefs' / 'main', b'MAIN-1' * 100)   # same bytes: would be refreshed
        self.rewrite(self.mod / 'exefs_patches' / 'set1' / 'abc.ips', b'PATCH-2')   # but this one changed: the variant builds again and writes its own record
        self.assertNotEqual(self.java('problem', str(self.pack)), 'READY')
        self.assertEqual((self.pack / '.mod-inputs.tsv').read_text(), rec)

    def test_changed_exefs_patches_file_is_not_ready(self):
        self.built()
        self.rewrite(self.mod / 'exefs_patches' / 'set1' / 'abc.ips', b'PATCH-22')
        self.assertEqual(self.java('problem', str(self.pack)), 'a mod changed since its build: Lumi (exefs_patches/set1/abc.ips)')

    def test_added_and_removed_files_count(self):
        self.built()
        (self.mod / 'exefs' / 'subsdk0').write_bytes(b'NEW')
        self.assertIn('Lumi (exefs/subsdk0)', self.java('problem', str(self.pack)))
        (self.mod / 'exefs' / 'subsdk0').unlink()
        self.assertEqual(self.java('problem', str(self.pack)), 'READY')
        (self.mod / 'exefs_patches' / 'set1' / 'abc.ips').unlink()
        self.assertIn('Lumi (exefs_patches/set1/abc.ips)', self.java('problem', str(self.pack)))

    def test_romfs_and_cheats_changes_stay_ready(self):
        self.built()
        self.rewrite(self.mod / 'romfs' / 'a.bin', b'R2-longer')
        self.rewrite(self.mod / 'cheats' / 'c.txt', b'C2-longer')
        (self.mod / 'romfs' / 'new.bin').write_bytes(b'N')
        self.assertEqual(self.java('problem', str(self.pack)), 'READY')

    def test_a_pack_without_a_record_works_as_before(self):
        self.rewrite(self.mod / 'exefs' / 'main', b'MAIN-2' * 100)
        self.assertEqual(self.java('problem', str(self.pack)), 'READY')

    def test_an_unreadable_record_is_no_record(self):
        (self.pack / '.mod-inputs.tsv').write_text('garbage\n')
        self.assertEqual(self.java('problem', str(self.pack)), 'READY')

    def test_missing_key_is_still_reported_first(self):
        self.built()
        (self.pack / 'main.android.key').unlink()
        self.assertEqual(self.java('problem', str(self.pack)), 'its build did not finish: main')

    def test_no_pack_is_still_not_built(self):
        self.assertEqual(self.java('problem', str(self.work / 'none')), 'not built')

    def test_a_new_record_after_the_rebuild_is_ready_again(self):
        self.built()
        self.rewrite(self.mod / 'exefs' / 'main', b'MAIN-2' * 100)
        self.assertNotEqual(self.java('problem', str(self.pack)), 'READY')
        self.built()
        self.assertEqual(self.java('problem', str(self.pack)), 'READY')


if __name__ == '__main__':
    unittest.main()
