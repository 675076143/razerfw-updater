// Reproduce Razer's UpdateInfo.ParseFWFile against BSUpdater.resources so phase-3a
// can hash the resource-generated firmware images the updater actually flashes.
//
// Algorithm (from RazerHeadsetFirmwareUpdater.exe -> Razer_Common/UpdateInfo.cs):
//   total = (long)resources[sizeLabel]
//   image = concat(resources[sectorLabel + i] as byte[]) for i=0,1,2,… while
//           written < total  (each chunk written whole)
//
// The three FW/*.bin files shipped in the SFX are STALE LEFTOVERS: their sizes
// match no size resource and their bytes differ from the reproduction. At flash
// time ParseFWFile regenerates all three from resources (FileMode.Create) before
// any write, so the resource-derived images — not the leftovers — are what v1.3.3
// flashes. See docs/re/blackshark-v3-updater.md.
//
// Correctness oracle (replaces the invalid "reproduce the shipped file" check):
// each sector family is contiguous from 0, sums BYTE-EXACT to its declared size,
// and is fully consumed (no sector beyond the size boundary). All three pass.
//
// usage: dotnet run --project tools/extract-resources -- <BSUpdater.resources> <out-dir>
//
// Commits NO firmware — prints hashes; the .bin images land in <out-dir> (a cache
// dir outside the repo). Phase 3b ports this extraction to Python for the flasher.

using System.Resources;
using System.Security.Cryptography;

if (args.Length != 2)
{
    Console.Error.WriteLine("usage: extract-resources <BSUpdater.resources> <out-dir>");
    return 2;
}

string resourcesPath = args[0];
string outDir = args[1];
Directory.CreateDirectory(outDir);

// Read every resource we can into a name->value map, mirroring ResourceSet.GetObject.
// byte[]/int are primitive ResourceTypeCodes (no BinaryFormatter); any entry that
// would need deserialization is skipped, not fatal.
var values = new Dictionary<string, object?>();
using (var reader = new ResourceReader(resourcesPath))
{
    var it = reader.GetEnumerator();
    while (it.MoveNext())
    {
        var key = (string)it.Key;
        try { values[key] = it.Value; }
        catch (Exception ex) { Console.WriteLine($"SKIP {key}: {ex.GetType().Name}"); }
    }
}
Console.WriteLine($"loaded {values.Count} resources from {resourcesPath}");

static string Sha256(byte[] data)
{
    using var sha = SHA256.Create();
    return Convert.ToHexString(sha.ComputeHash(data)).ToLowerInvariant();
}

// Materialise one image by concatenating "<sectorLabel>N" byte[] chunks until the
// running total reaches the declared size — exactly ParseFWFile's loop — and check
// the size-consistency oracle: exact sum and full consumption of the family.
(byte[] Image, bool Consistent) Materialise(string sizeLabel, string sectorLabel)
{
    if (!values.TryGetValue(sizeLabel, out var sizeObj) || sizeObj is null)
        throw new KeyNotFoundException($"size resource '{sizeLabel}' missing");
    long total = Convert.ToInt64(sizeObj);

    using var ms = new MemoryStream();
    long written = 0;
    int i = 0;
    while (written < total)
    {
        if (!values.TryGetValue(sectorLabel + i, out var chunkObj) || chunkObj is not byte[] chunk)
            throw new KeyNotFoundException($"sector resource '{sectorLabel}{i}' missing or not byte[]");
        ms.Write(chunk, 0, chunk.Length);
        written += chunk.Length;
        i++;
    }
    bool boundaryClean = !values.ContainsKey(sectorLabel + i);   // no sector past the size
    bool consistent = written == total && boundaryClean;
    Console.WriteLine($"    {sizeLabel}: declared {total}, wrote {written} across {i} sector(s), boundaryClean={boundaryClean}");
    return (ms.ToArray(), consistent);
}

// (role, sizeLabel, sectorLabel, outName) for the three 0576/0577 images.
var specs = new (string Role, string Size, string Sector, string Out)[]
{
    ("headset_slave",  "HS Slave FW Size", "HS Slave FW Sector", "headsetslavefw.bin"),
    ("dongle",         "DG FW Size",       "DG FW Sector",       "donglefw.bin"),
    ("headset_master", "HS FW Size",       "HS FW Sector",       "headsetfw.bin"),
};

int exit = 0;
foreach (var (role, size, sector, outName) in specs)
{
    byte[] img;
    bool consistent;
    try { (img, consistent) = Materialise(size, sector); }
    catch (Exception ex) { Console.WriteLine($"IMG  {role,-16} FAILED: {ex.Message}"); exit = 1; continue; }

    File.WriteAllBytes(Path.Combine(outDir, outName), img);
    var note = consistent ? "  oracle ✓" : "  ORACLE ✗ (size/sector inconsistent)";
    Console.WriteLine($"IMG  {role,-16} {outName,-20} {img.Length,10} bytes  sha256={Sha256(img)}{note}");
    if (!consistent) exit = 1;
}

if (exit != 0)
    Console.Error.WriteLine("FAILED: size-consistency oracle failed — do not trust these hashes.");
return exit;
