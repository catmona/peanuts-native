package dev.peanuts.build;

import java.io.File;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;

/**
 * The code a build with mods took from the mods' folders, as it was when the build began, kept in the variant's pack ({@link #RECORD}) so that a mod updated
 * in place (same folder, same version: a modder's new build of a module, a player copying new files over) is noticed. The variant's id only holds each code
 * mod's folder name, version and place ({@code ModStore.codeModsHash}), not its files, and {@code ModdedBuild.variantProblem} only looks for the pack's
 * own files, so such a variant stayed "ready" and the game ran the old code until the key files in the pack were deleted by hand.
 *
 * <p>What is recorded: every file under each mod's {@code exefs/} and {@code exefs_patches/} (the two places the rewrite step reads: {@code --mod-exefs} and
 * {@code --mod-patches}, from the build's own extra arguments), by path, size, time and SHA-256. {@code romfs/} and {@code cheats/} are not: they are read
 * at each start. The check ({@link #changed}) lists the same folders again and compares size and time; a file whose time or size differs is hashed, and only a
 * different hash counts (a copy of the same bytes does not cause a build). Cost at a start: a listing and a stat per file, a hash only for a file that looks
 * touched. A pack without the record (built before this existed) is not checked: it works as before. Plain Java, tested on the JVM alone.
 */
public final class ModInputs {
    private ModInputs() {}

    /** The file in the variant's pack folder */
    public static final String RECORD = ".mod-inputs.tsv";

    /** What a mod's code is read from, inside its folder */
    private static final String[] PLACES = {"exefs", "exefs_patches"};

    /**
     * The folders to record, from the modded rewrite step's extra arguments ({@link ModdedBuild#rewriteArgv}, one token per line): for each
     * {@code --mod-exefs NAME=<mod>/exefs/NAME} the {@code exefs} folder, for each {@code --mod-patches NAME=<mod>/exefs_patches/<set>} the
     * {@code exefs_patches} folder, so that a file added there later is seen too. Both of a mod when the mod has them. Sorted, without repeats.
     */
    public static List<File> roots(String modArgs) {
        TreeMap<String, File> out = new TreeMap<>();
        if (modArgs == null) return new ArrayList<>();
        String[] t = modArgs.split("\n");
        for (int i = 0; i + 1 < t.length; i++) {
            if (!t[i].equals("--mod-exefs") && !t[i].equals("--mod-patches")) continue;
            int eq = t[i + 1].indexOf('=');
            File p = eq < 0 ? null : new File(t[i + 1].substring(eq + 1));
            File dir = p == null ? null : p.getParentFile();   // the exefs folder, or the exefs_patches folder
            File mod = dir == null ? null : dir.getParentFile();
            if (mod == null) continue;
            for (String place : PLACES) {
                File d = new File(mod, place);
                if (d.isDirectory()) out.put(d.getPath(), d);
            }
        }
        return new ArrayList<>(out.values());
    }

    /** The record's text for these folders as they are now: a root row each, then a row per file (path, size, time, SHA-256), tab separated, in path order */
    public static String snapshot(List<File> roots) throws IOException {
        StringBuilder b = new StringBuilder("format\t1\n");
        for (File root : roots) {
            b.append("root\t").append(root.getPath()).append('\n');
            for (File f : files(root)) b.append("file\t").append(f.getPath()).append('\t').append(f.length()).append('\t').append(f.lastModified()).append('\t').append(sha256(f)).append('\n');
        }
        return b.toString();
    }

    /** Takes the snapshot of the folders modArgs names, to be written by {@link #write} when the build has ended well; null when there is nothing to record or it cannot be read */
    public static String take(String modArgs) {
        try {
            List<File> roots = roots(modArgs);
            return roots.isEmpty() ? null : snapshot(roots);
        } catch (IOException | RuntimeException e) {
            return null;
        }
    }

    /** Writes a {@link #take}n snapshot into the variant's pack; quiet when it cannot be (the pack then has no record, as one built before: not checked) */
    public static void write(File variantPack, String snapshot) {
        try {
            if (snapshot == null) { Files.deleteIfExists(new File(variantPack, RECORD).toPath()); return; }   // nothing to record: no stale record of an earlier build stays
            Files.write(new File(variantPack, RECORD).toPath(), snapshot.getBytes(StandardCharsets.UTF_8));
        } catch (IOException | RuntimeException e) { /* not checked */ }
    }

    /**
     * What differs between the variant's record and the mods' folders now, in a few words ({@code <mod folder> (<path in it>)}); null when nothing does, when there
     * is no record, or when it cannot be read. A file changed, added, removed, or a folder that is gone counts.
     */
    public static String changed(File variantPack) {
        File rec = new File(variantPack, RECORD);
        if (!rec.isFile()) return null;
        List<String> lines;
        try {
            lines = Files.readAllLines(rec.toPath(), StandardCharsets.UTF_8);
        } catch (IOException | RuntimeException e) {
            return null;
        }
        if (lines.isEmpty() || !lines.get(0).equals("format\t1")) return null;
        Map<File, Map<String, String[]>> byRoot = new LinkedHashMap<>();
        Map<String, String[]> cur = null;
        for (String line : lines) {
            String[] c = line.split("\t", -1);
            if (c[0].equals("root") && c.length == 2) byRoot.put(new File(c[1]), cur = new TreeMap<>());
            else if (c[0].equals("file") && c.length == 5 && cur != null) cur.put(c[1], new String[] {c[2], c[3], c[4]});
            else if (!c[0].equals("format") && !line.isEmpty()) return null;   // not a record of this version
        }
        try {
            for (Map.Entry<File, Map<String, String[]>> e : byRoot.entrySet()) {
                File root = e.getKey();
                Map<String, String[]> was = new TreeMap<>(e.getValue());
                for (File f : files(root)) {
                    String[] w = was.remove(f.getPath());
                    if (w == null || !same(f, w)) return where(root, f);
                }
                if (!was.isEmpty()) return where(root, new File(was.keySet().iterator().next()));
            }
        } catch (IOException | RuntimeException ex) {
            return null;   // unreadable now: the start will say so itself
        }
        return null;
    }

    private static boolean same(File f, String[] w) throws IOException {
        if (String.valueOf(f.length()).equals(w[0]) && String.valueOf(f.lastModified()).equals(w[1])) return true;
        return String.valueOf(f.length()).equals(w[0]) && sha256(f).equals(w[2]);   // touched or copied over with the same bytes
    }

    /** {@code <mod folder> (<exefs/...>)}: the mod folder's name, and the file's path inside the mod */
    private static String where(File root, File f) {
        File mod = root.getParentFile();
        String name = mod == null ? root.getName() : mod.getName();
        String in = mod == null ? f.getName() : mod.toPath().relativize(f.toPath()).toString().replace(File.separatorChar, '/');
        return name + " (" + in + ")";
    }

    /** Every file under dir, in path order (none when it is not a folder) */
    private static List<File> files(File dir) {
        List<File> out = new ArrayList<>();
        File[] kids = dir.listFiles();
        if (kids == null) return out;
        Arrays.sort(kids);
        for (File k : kids) {
            if (k.isDirectory()) out.addAll(files(k));
            else if (k.isFile()) out.add(k);
        }
        return out;
    }

    private static String sha256(File f) throws IOException {
        try (InputStream in = Files.newInputStream(f.toPath())) {
            MessageDigest d = MessageDigest.getInstance("SHA-256");
            byte[] buf = new byte[1 << 16];
            for (int n; (n = in.read(buf)) > 0; ) d.update(buf, 0, n);
            StringBuilder s = new StringBuilder();
            for (byte x : d.digest()) s.append(String.format("%02x", x));
            return s.toString();
        } catch (java.security.NoSuchAlgorithmException e) {
            throw new IOException(e);
        }
    }
}
