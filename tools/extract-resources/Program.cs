// Materialise the firmware images that Razer's Windows updaters embed in their
// standalone .NET `.resources` files, so phase-3a can hash what the updater
// actually flashes (constraint 3: nothing is flashed whose sha256 is not indexed).
//
// Three vendor updaters and two genuinely different embeddings — concatenated
// byte[] sectors, and Intel-HEX text lines — hence one verb per updater plus a
// generic one, over two writers:
//
//   blackshark <BSUpdater.resources> <out-dir>      (default if no verb is given)
//       Reproduces UpdateInfo.ParseFWFile from RazerHeadsetFirmwareUpdater.exe:
//           total = (long)resources[sizeLabel]
//           image = concat(resources[sectorLabel + i] as byte[]) for i=0,1,2,…
//                   while written < total   (each chunk written whole)
//       The three FW/*.bin files shipped in that SFX are STALE LEFTOVERS: their
//       sizes match no size resource and their bytes differ from the reproduction.
//       At flash time ParseFWFile regenerates all three (FileMode.Create) before
//       any write, so the resource-derived images are what v1.3.3 flashes.
//       Oracle: each sector family is contiguous from 0, sums BYTE-EXACT to its
//       declared size, and is fully consumed (no sector past the size boundary).
//       See docs/re/blackshark-v3-updater.md.
//
//   deathadder <DeviceUpdater.resources> <out-dir>
//       Reproduces the two images BLECustomerFWU.exe builds:
//         * FW.bin           — the 2.4 GHz receiver image. UpdateInfo stores the
//           dongle firmware as Intel-HEX *text lines* ("DockFWLine0".."N",
//           "DockFWLineNum"); backgroundWorkerProcessFWData_DoWork parses them
//           into a 0xFF-padded flat binary. Reproduced byte-for-byte here,
//           including the 512-byte block buffering.
//         * Madison_Mouse.dat / .bin — the mouse image, a Nordic Secure DFU pair
//           stored verbatim as the "InitPKTData" / "FWPKTData" byte[] resources.
//       Oracles: every HEX record's checksum is valid and the records are
//       contiguous, so len(FW.bin) == EndAddr - StartAddr exactly; the mouse
//       blobs match their declared lengths, the init packet matches its declared
//       CRC32, and the init packet's signed SHA-256 (stored byte-reversed, as
//       nrfutil writes it) equals the SHA-256 of the extracted .bin.
//       See docs/re/deathadder-v2-x-updater.md.
//
//   intelhex <.resources> <out-dir> <lineKey> <countKey> <outName>
//       The Intel-HEX half of `deathadder`, with the resource key names supplied
//       rather than hardcoded. Razer's CustomerFWU2Point5 host reuses one writer
//       across products and only renames the keys: the DeathAdder's updater calls
//       them "DockFWLine"/"DockFWLineNum", the Ornata V3 X's updater indexes them
//       per device as "Dev<N>FWLine"/"Dev<N>FWLineNum". The assembly code is
//       identical -- same BLVer != 1 / DevFWType == 2 branch, same 512-byte
//       0xFF-filled blocks -- so `deathadder` now calls this with its own keys and
//       there is exactly one copy of the writer to audit.
//       Ornata V3 X: line/count keys "Dev2FWLine"/"Dev2FWLineNum" for PID 02A2
//       ("Dev1..." is PID 0294, a variant this project has never seen).
//
//   list <any .resources>
//       Dump every key with its type and, for byte[], length + sha256. Use this
//       first when meeting a new updater.
//
// Commits NO firmware — prints hashes; the images land in <out-dir> (a cache dir
// outside the repo). Phase 3b ports these extractions to Python for the flasher.

using System.Resources;
using System.Security.Cryptography;

string verb = "blackshark";
string[] rest = args;
if (args.Length > 0 && args[0] is "blackshark" or "deathadder" or "intelhex" or "list")
{
    verb = args[0];
    rest = args[1..];
}

int wanted = verb switch { "list" => 1, "intelhex" => 5, _ => 2 };
if (rest.Length != wanted)
{
    Console.Error.WriteLine("usage: extract-resources [blackshark] <BSUpdater.resources> <out-dir>");
    Console.Error.WriteLine("       extract-resources deathadder <DeviceUpdater.resources> <out-dir>");
    Console.Error.WriteLine("       extract-resources intelhex <.resources> <out-dir> <lineKey> <countKey> <outName>");
    Console.Error.WriteLine("       extract-resources list <any .resources>");
    return 2;
}

string resourcesPath = rest[0];

// Read every resource we can into a name->value map, mirroring ResourceSet.GetObject.
// byte[]/int/string are primitive ResourceTypeCodes (no BinaryFormatter); any entry
// that would need deserialization is skipped, not fatal.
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

if (verb == "list")
{
    foreach (var kv in values.OrderBy(kv => kv.Key, StringComparer.Ordinal))
    {
        string info = kv.Value switch
        {
            byte[] b => $"byte[{b.Length}] sha256={Sha256(b)}",
            string s => "string " + (s.Length > 100 ? s[..100] + $"…({s.Length})" : s),
            null => "null",
            var v => $"{v.GetType().Name} {v}",
        };
        Console.WriteLine($"{kv.Key}\t{info}");
    }
    return 0;
}

string outDir = rest[1];
Directory.CreateDirectory(outDir);
return verb switch
{
    "deathadder" => DeathAdder(),
    "intelhex" => IntelHex(rest[2], rest[3], rest[4], "image") ? 0 : 1,
    _ => BlackShark(),
};

static string Sha256(byte[] data)
{
    using var sha = SHA256.Create();
    return Convert.ToHexString(sha.ComputeHash(data)).ToLowerInvariant();
}

// CRC-32 (IEEE 802.3, reflected, init/xorout 0xFFFFFFFF) — the algorithm in
// BLECustomerFWU.exe's Crc32 class and in Nordic's DFU protocol.
static uint Crc32(byte[] data)
{
    var table = new uint[256];
    for (uint i = 0; i < 256; i++)
    {
        uint c = i;
        for (int k = 0; k < 8; k++) c = (c & 1) != 0 ? 0xEDB88320u ^ (c >> 1) : c >> 1;
        table[i] = c;
    }
    uint crc = 0xFFFFFFFFu;
    foreach (byte b in data) crc = table[(byte)(crc ^ b)] ^ (crc >> 8);
    return ~crc;
}

// ---------------------------------------------------------------- BlackShark --

int BlackShark()
{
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
}

// ------------------------------------------------------------------ IntelHex --

// Materialise one image stored as Intel-HEX *text lines* under "<lineKey>N" for
// N in 0..<countKey>-1, exactly as CustomerFWU2Point5's
// backgroundWorkerProcessFWData_DoWork writes it (BLVer != 1 / DevFWType == 2
// branch: 512-byte blocks pre-filled 0xFF). Returns true if every oracle held.
//
// Shared by `deathadder` and `intelhex` because Razer ships one writer under
// different resource key names -- see the header. Keep it that way: a second copy
// is a second thing to audit, and the hashes it prints are what constraint 3
// authorises a flasher to write.
bool IntelHex(string lineKey, string countKey, string outName, string role)
{
    uint lineNum = Convert.ToUInt32(values[countKey]);
    int present = 0;
    while (values.ContainsKey(lineKey + present)) present++;

    // Oracle part 1: independent Intel-HEX validation (per-record checksum, contiguity).
    bool checksumsOk = true, contiguous = true, first = true;
    uint upper = 0, expect = 0, minAddr = uint.MaxValue, maxAddr = 0;
    long dataBytes = 0;
    for (int i = 0; i < present && checksumsOk; i++)
    {
        string s = (string)values[lineKey + i]!;
        if (s.Length < 11 || s[0] != ':' || s.Length % 2 == 0) { checksumsOk = false; break; }
        int n = (s.Length - 1) / 2;
        var rec = new byte[n];
        for (int k = 0; k < n; k++) rec[k] = Convert.ToByte(s.Substring(1 + k * 2, 2), 16);
        byte sum = 0;
        foreach (byte b in rec) sum += b;
        if (sum != 0) { checksumsOk = false; break; }
        if (rec[3] == 4) upper = (uint)((rec[4] << 8) | rec[5]);
        else if (rec[3] == 0)
        {
            uint addr = upper * 65536u + (uint)((rec[1] << 8) | rec[2]);
            if (first) { minAddr = addr; first = false; }
            else if (addr != expect) contiguous = false;
            expect = addr + rec[0];
            dataBytes += rec[0];
            if (addr + rec[0] > maxAddr) maxAddr = addr + rec[0];
        }
    }
    Console.WriteLine($"    {countKey}={lineNum} present={present} match={lineNum == present}; " +
                      $"hex checksums={(checksumsOk ? "valid" : "INVALID")} contiguous={contiguous} " +
                      $"span=0x{minAddr:X8}..0x{maxAddr:X8} dataBytes={dataBytes}");

    // Faithful reproduction of backgroundWorkerProcessFWData_DoWork's writer
    // (DevFWType 2 / BLVer != 1 branch), 512-byte blocks pre-filled 0xFF.
    byte[] image;
    uint startAddr = 0, endAddr = 0;
    {
        using var ms = new MemoryStream();
        var block = new byte[512];
        Array.Fill(block, (byte)0xFF);
        uint prevEnd = 0, seg = 0;
        int pos = 0;
        bool beginSet = false;
        for (int i = 0; i < lineNum; i++)
        {
            string text = (string)values[lineKey + i]!;
            ushort lowAddr = Convert.ToUInt16(text.Substring(3, 4), 16);
            int type = Convert.ToInt32(text.Substring(7, 2), 16);
            int count = Convert.ToInt32(text.Substring(1, 2), 16);
            if (type == 4)
            {
                seg = Convert.ToUInt16(text.Substring(9, count * 2), 16);
            }
            else if (type == 0)
            {
                uint addr = seg * 64 * 1024 + lowAddr;
                if (!beginSet) { beginSet = true; startAddr = addr; }
                if (prevEnd == 0) prevEnd = addr;
                else if (addr != prevEnd)
                {
                    if (pos + addr - prevEnd >= 512)
                    {
                        ms.Write(block, 0, 512);
                        Array.Fill(block, (byte)0xFF);
                        prevEnd = prevEnd + 512 - (uint)pos;
                        pos = (int)(addr - prevEnd);
                        for (int j = 0; j < pos / 512; j++) ms.Write(block, 0, 512);
                        pos %= 512;
                    }
                    else pos = (int)(pos + addr - prevEnd);
                }
                for (int j = 0; j < count; j++)
                {
                    if (pos == 512)
                    {
                        ms.Write(block, 0, 512);
                        Array.Fill(block, (byte)0xFF);
                        pos = 0;
                    }
                    block[pos++] = Convert.ToByte(text.Substring(9 + j * 2, 2), 16);
                    addr++;
                }
                prevEnd = addr;
                endAddr = addr;
            }
        }
        if (pos > 0) ms.Write(block, 0, pos);
        image = ms.ToArray();
    }

    // Oracle part 2: with contiguous records the padded image must be exactly the span.
    bool spanOk = image.LongLength == endAddr - startAddr;
    bool imageOk = checksumsOk && contiguous && spanOk && lineNum == present;
    File.WriteAllBytes(Path.Combine(outDir, outName), image);
    Console.WriteLine($"IMG  {role,-16} {outName,-20} {image.Length,10} bytes  sha256={Sha256(image)}" +
                      $"  StartAddr=0x{startAddr:X8} EndAddr=0x{endAddr:X8}{(imageOk ? "  oracle ✓" : "  ORACLE ✗")}");
    if (!imageOk)
        Console.Error.WriteLine($"FAILED: the Intel-HEX oracle failed for {role} — do not trust this hash.");
    return imageOk;
}

// ---------------------------------------------------------------- DeathAdder --

int DeathAdder()
{
    int exit = 0;

    Console.WriteLine($"    ProductName={values.GetValueOrDefault("ProductName")}  " +
                      $"Dock={values.GetValueOrDefault("DockVID")}:{values.GetValueOrDefault("DockPID")} " +
                      $"DockBL={values.GetValueOrDefault("DockBLVID")}:{values.GetValueOrDefault("DockBLPID")} " +
                      $"Mouse={values.GetValueOrDefault("MouseVID")}:{values.GetValueOrDefault("MousePID")}");
    Console.WriteLine($"    DockNXPFWVer={values.GetValueOrDefault("DockNXPFWVer")}  " +
                      $"MouseFWVer={values.GetValueOrDefault("MouseFWVer")}  " +
                      $"MouseDfuNam={values.GetValueOrDefault("MouseDfuNam")}");

    // --- receiver: Intel HEX text lines -> 0xFF-padded flat image ---------------
    if (!IntelHex("DockFWLine", "DockFWLineNum", "FW.bin", "receiver")) exit = 1;

    // --- mouse: Nordic Secure DFU init packet + application image --------------
    var init = (byte[])values["InitPKTData"]!;
    var app = (byte[])values["FWPKTData"]!;
    long initLen = Convert.ToInt64(values["InitPKTDataLen"]);
    long appLen = Convert.ToInt64(values["FWPKTDataLen"]);
    uint initCrcDeclared = Convert.ToUInt32(values["InitPKTDataCRC"]);
    uint initCrc = Crc32(init);
    bool initOk = init.LongLength == initLen && initCrc == initCrcDeclared;
    bool appLenOk = app.LongLength == appLen;

    // Oracle part 3: the init packet is a signed Nordic dfu-cc protobuf. Its
    // SHA-256 field (hash_type 3) is stored byte-reversed by nrfutil; reversed
    // back it must equal the SHA-256 of the application image we extracted.
    string appSha = Sha256(app);
    string? signedSha = ExtractSignedSha256(init);
    bool hashOk = signedSha is not null && signedSha == appSha;

    File.WriteAllBytes(Path.Combine(outDir, "Madison_Mouse.dat"), init);
    File.WriteAllBytes(Path.Combine(outDir, "Madison_Mouse.bin"), app);
    Console.WriteLine($"IMG  {"mouse_init",-16} {"Madison_Mouse.dat",-20} {init.Length,10} bytes  sha256={Sha256(init)}" +
                      $"  crc32=0x{initCrc:X8} declared=0x{initCrcDeclared:X8}{(initOk ? "  oracle ✓" : "  ORACLE ✗")}");
    Console.WriteLine($"IMG  {"mouse_app",-16} {"Madison_Mouse.bin",-20} {app.Length,10} bytes  sha256={appSha}" +
                      $"  signedSha256={signedSha ?? "<not found>"}{(appLenOk && hashOk ? "  oracle ✓" : "  ORACLE ✗")}");
    if (!initOk || !appLenOk || !hashOk) exit = 1;

    if (exit != 0)
        Console.Error.WriteLine("FAILED: an extraction oracle failed — do not trust these hashes.");
    return exit;
}

// Pull the SHA-256 out of a Nordic dfu-cc init packet and un-reverse it. Rather
// than link a protobuf runtime, look for the InitCommand.hash submessage tag
// sequence: 0x42 <len> 0x08 0x03 0x12 0x20 <32 bytes>  (field 8 = hash,
// hash.hash_type = 3 = SHA256, hash.hash = 32 bytes). Returns null if absent.
static string? ExtractSignedSha256(byte[] initPacket)
{
    for (int i = 0; i + 38 <= initPacket.Length; i++)
    {
        if (initPacket[i] == 0x42 && initPacket[i + 2] == 0x08 && initPacket[i + 3] == 0x03
            && initPacket[i + 4] == 0x12 && initPacket[i + 5] == 0x20)
        {
            var hash = new byte[32];
            Array.Copy(initPacket, i + 6, hash, 0, 32);
            Array.Reverse(hash);   // nrfutil stores the digest little-endian
            return Convert.ToHexString(hash).ToLowerInvariant();
        }
    }
    return null;
}
