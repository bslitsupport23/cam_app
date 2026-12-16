// Office Lite launcher: a tiny Windows exe that carries OfficeLite.html inside itself.
// On start it copies the page to %LOCALAPPDATA%\OfficeLite and opens it in a locked-down,
// fully OFFLINE Microsoft Edge app window:
//   - its own Edge profile (your normal Edge, sync and extensions are not used)
//   - every network request goes to a dead proxy (127.0.0.1:9), so nothing can go online
//   - background services (sync, updates, telemetry, pings) are switched off
// "Open with" / double-click: OfficeLite.exe <file> opens that document directly (see OpenPage).
// Compiled with the C# compiler that ships with Windows (.NET Framework 4.x); no NuGet packages.
using System;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Net.NetworkInformation;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;

[assembly: AssemblyTitle("Office Lite")]
[assembly: AssemblyDescription("Offline Word, Excel and PowerPoint. Developed by BSL IT Support.")]
[assembly: AssemblyProduct("Office Lite")]
[assembly: AssemblyCompany("BSL IT Support")]
[assembly: AssemblyCopyright("Copyright (c) 2026 BSL IT Support")]
[assembly: AssemblyVersion("1.3.1.0")]
[assembly: AssemblyFileVersion("1.3.1.0")]
// P/Invoke DLLs are looked up in System32 only (never next to the exe, e.g. in Downloads)
[assembly: DefaultDllImportSearchPaths(DllImportSearchPath.System32)]

static class OfficeLiteLauncher
{
    const string Title = "Office Lite";

    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool SetDefaultDllDirectories(uint flags);
    const uint LOAD_LIBRARY_SEARCH_SYSTEM32 = 0x800;

    [STAThread]
    static int Main(string[] argv)
    {
        // DLL-planting guard: from here on, Windows loads DLLs only from System32, not from the exe's folder
        try { SetDefaultDllDirectories(LOAD_LIBRARY_SEARCH_SYSTEM32); } catch { }
        try
        {
            string dir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "OfficeLite");
            Directory.CreateDirectory(dir);
            if ((File.GetAttributes(dir) & FileAttributes.ReparsePoint) != 0)
                throw new InvalidOperationException("The Office Lite data folder is a link to somewhere else, which is not allowed:\n\n" + dir);
            // (a junction here could redirect the writes and deletes below, e.g. when the exe is ever run elevated)
            string page = Path.Combine(dir, "OfficeLite.html");

            byte[] data = ReadResource("OfficeLite.html");
            if (!File.Exists(page) || !SameBytes(File.ReadAllBytes(page), data))
                File.WriteAllBytes(page, data);

            // A document passed by Windows ("Open with", double-click, drag onto the exe)
            string doc = argv.Length > 0 ? argv[0] : null;
            string edge = FindEdge();
            // Only Edge can be locked offline (own profile, dead proxy, no DNS). Another browser could follow a link or
            // a file://server path onto the network, so there is no fallback to the default browser.
            if (edge == null)
                throw new InvalidOperationException("Microsoft Edge was not found in Program Files. Office Lite runs only in its own " +
                    "locked, offline Edge window. Ask IT support to install Microsoft Edge.");
            if (doc != null) page = OpenPage(dir, data, doc);
            bool started = false;
            try
            {
                // the "dead" proxy port must really be dead: any program listening there could act as a proxy
                foreach (IPEndPoint ep in IPGlobalProperties.GetIPGlobalProperties().GetActiveTcpListeners())
                    if (ep.Port == DeadPort && (IPAddress.IsLoopback(ep.Address) || ep.Address.Equals(IPAddress.Any) || ep.Address.Equals(IPAddress.IPv6Any)))
                        throw new InvalidOperationException("Another program is listening on local port " + DeadPort + ", which Office Lite uses as its " +
                            "dead (offline) proxy. Office Lite will not start until that program is closed. Ask IT support.");

                string profile = Path.Combine(dir, "EdgeProfile");
                string url = new Uri(page).AbsoluteUri;
                // Offline lock, in layers: a dead proxy, a DNS resolver that resolves nothing, and Edge's own online services
                // switched off. NOTE: a company Edge proxy POLICY overrides --proxy-server; with an IP-address proxy the
                // browser can then reach the network. The real guarantee is the page's own CSP (connect/img/frame 'none'),
                // backed by a firewall/AppLocker rule (see docs/COMPLIANCE.md).
                string args =
                    "--user-data-dir=\"" + profile + "\"" +
                    " --proxy-server=\"http://127.0.0.1:" + DeadPort + "\" --proxy-bypass-list=\"<-loopback>\"" +
                    " --host-resolver-rules=\"MAP * ~NOTFOUND\"" +
                    " --disable-background-networking --disable-sync --disable-component-update" +
                    " --disable-domain-reliability --no-pings --no-first-run --no-default-browser-check" +
                    " --disable-extensions --disable-default-apps --no-service-autorun --metrics-recording-only" +
                    " --disable-crash-reporter --disable-breakpad --disable-client-side-phishing-detection" +
                    " --force-webrtc-ip-handling-policy=disable_non_proxied_udp" +
                    " --disable-features=msEdgeTranslate,AutofillServerCommunication,OptimizationHints,MediaRouter,DialMediaRouteProvider," +
                    "msSmartScreenProtection,msImplicitSignin,msEdgeShopping,msEdgeSidebarV2,msHubApps,NetworkTimeServiceQuerying," +
                    "CertificateTransparencyComponentUpdater,InterestFeedContentSuggestions" +
                    " --app=\"" + url + "\"";

                ProcessStartInfo psi = new ProcessStartInfo(edge, args);
                psi.UseShellExecute = false;
                Process.Start(psi); started = true;
                return 0;
            }
            finally
            {
                // the one-time page holds the document's contents: remove it once Edge has read it (also on errors)
                if (doc != null) { if (started) Thread.Sleep(ReadWait); TryDelete(page); }
            }
        }
        catch (Exception e)
        {
            MessageBox.Show("Office Lite could not start:\n\n" + e.Message, Title, MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }

    static readonly string[] DocTypes = { ".docx", ".xlsx", ".xlsm", ".pptx", ".odt", ".ods", ".odp", ".csv", ".txt" };
    const long MaxDoc = 100L * 1024 * 1024;
    const int DeadPort = 9;
    static int ReadWait = 20000;   // grows with the document size (a big file takes Edge longer to read)

    // The page cannot read files from disk by itself (and must not: it has no file or network access).
    // So the launcher reads the chosen file and writes a one-time copy of the app page that carries the
    // file as base64 text in an inert <template> element. The app's script (unchanged, still pinned by
    // the CSP hash) picks it up and opens it like a dropped file. The copy is deleted after 20 seconds
    // and any leftovers on the next start.
    static string OpenPage(string dir, byte[] app, string doc)
    {
        foreach (string old in Directory.GetFiles(dir, "open-*.html"))
            if (File.GetLastWriteTimeUtc(old) < DateTime.UtcNow.AddMinutes(-2)) TryDelete(old);

        string path = Path.GetFullPath(doc);
        string ext = Path.GetExtension(path).ToLowerInvariant();
        if (Array.IndexOf(DocTypes, ext) < 0)
            throw new InvalidOperationException("Office Lite cannot open " + (ext.Length > 0 ? ext : "this kind of") + " files.\n\n" + path);
        if (!File.Exists(path)) throw new FileNotFoundException("File not found:\n\n" + path);

        byte[] bytes;
        using (FileStream fs = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
        {
            // size checked on the opened handle (a file that grows after a separate check cannot slip past)
            long len = fs.Length;
            if (len > MaxDoc) throw new InvalidOperationException("The file is larger than 100 MB:\n\n" + path);
            bytes = new byte[len];
            ReadWait = (int)Math.Min(90000, 20000 + len / (1024 * 1024) * 600);
            int off = 0;
            while (off < bytes.Length) { int n = fs.Read(bytes, off, bytes.Length - off); if (n <= 0) break; off += n; }
        }
        string html = new UTF8Encoding(false).GetString(app);
        int at = html.IndexOf("<body>", StringComparison.Ordinal);
        if (at < 0) throw new InvalidOperationException("Embedded app page is damaged.");
        at += "<body>".Length;
        string boot = "<template id=\"olBoot\" data-name=\"" + System.Net.WebUtility.HtmlEncode(Path.GetFileName(path)) + "\">" +
            Convert.ToBase64String(bytes) + "</template>";
        string page = Path.Combine(dir, "open-" + Guid.NewGuid().ToString("N") + ".html");
        File.WriteAllText(page, html.Substring(0, at) + boot + html.Substring(at), new UTF8Encoding(false));
        return page;
    }

    static void TryDelete(string f) { try { File.Delete(f); } catch { } }

    static byte[] ReadResource(string name)
    {
        using (Stream s = Assembly.GetExecutingAssembly().GetManifestResourceStream(name))
        {
            if (s == null) throw new InvalidOperationException("Embedded app is missing from the exe.");
            byte[] buf = new byte[s.Length];
            int off = 0;
            while (off < buf.Length)
            {
                int n = s.Read(buf, off, buf.Length - off);
                if (n <= 0) break;
                off += n;
            }
            return buf;
        }
    }

    static bool SameBytes(byte[] a, byte[] b)
    {
        if (a.Length != b.Length) return false;
        for (int i = 0; i < a.Length; i++) if (a[i] != b[i]) return false;
        return true;
    }

    // Only a system-wide Edge is trusted: Program Files is writable by administrators only, so a normal
    // user (or malware running as that user) cannot swap in a fake msedge.exe. Per-user installs
    // (%LOCALAPPDATA%) and the per-user registry (HKCU) are deliberately NOT used.
    static string FindEdge()
    {
        string pf86 = Environment.GetFolderPath(Environment.SpecialFolder.ProgramFilesX86);
        string pf = Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles);
        foreach (string root in new string[] { pf86, pf })
        {
            // an empty or relative folder would make the path relative to the current directory: never use it
            if (string.IsNullOrEmpty(root) || !Path.IsPathRooted(root)) continue;
            string c = Path.Combine(root, @"Microsoft\Edge\Application\msedge.exe");
            if (File.Exists(c)) return c;
        }
        using (RegistryKey k = Registry.LocalMachine.OpenSubKey(@"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe"))
        {
            if (k != null)
            {
                string p = (k.GetValue("") as string ?? "").Trim('"');
                if (p.Length > 0 && File.Exists(p) && (UnderDir(p, pf86) || UnderDir(p, pf))) return p;
            }
        }
        return null;
    }

    static bool UnderDir(string file, string dir)
    {
        if (string.IsNullOrEmpty(dir)) return false;
        string f = Path.GetFullPath(file), d = Path.GetFullPath(dir).TrimEnd('\\') + "\\";
        return f.StartsWith(d, StringComparison.OrdinalIgnoreCase);
    }
}
