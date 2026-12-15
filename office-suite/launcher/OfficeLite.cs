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
using System.Reflection;
using System.Text;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;

[assembly: AssemblyTitle("Office Lite")]
[assembly: AssemblyDescription("Offline Word, Excel and PowerPoint. Developed by BSL IT Support.")]
[assembly: AssemblyProduct("Office Lite")]
[assembly: AssemblyCompany("BSL IT Support")]
[assembly: AssemblyCopyright("Copyright (c) 2026 BSL IT Support")]
[assembly: AssemblyVersion("1.3.0.0")]
[assembly: AssemblyFileVersion("1.3.0.0")]

static class OfficeLiteLauncher
{
    const string Title = "Office Lite";

    [STAThread]
    static int Main(string[] argv)
    {
        try
        {
            string dir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "OfficeLite");
            Directory.CreateDirectory(dir);
            string page = Path.Combine(dir, "OfficeLite.html");

            byte[] data = ReadResource("OfficeLite.html");
            if (!File.Exists(page) || !SameBytes(File.ReadAllBytes(page), data))
                File.WriteAllBytes(page, data);

            // A document passed by Windows ("Open with", double-click, drag onto the exe)
            string doc = argv.Length > 0 ? argv[0] : null;
            if (doc != null) page = OpenPage(dir, data, doc);

            string edge = FindEdge();
            if (edge == null)
            {
                MessageBox.Show("Microsoft Edge was not found, so Office Lite will open in your default browser.\n\n" +
                    "The page still blocks all network access by itself.", Title, MessageBoxButtons.OK, MessageBoxIcon.Information);
                Process.Start(page);
                return 0;
            }

            string profile = Path.Combine(dir, "EdgeProfile");
            string url = new Uri(page).AbsoluteUri;
            string args =
                "--user-data-dir=\"" + profile + "\"" +
                " --proxy-server=\"http://127.0.0.1:9\" --proxy-bypass-list=\"<-loopback>\"" +
                " --disable-background-networking --disable-sync --disable-component-update" +
                " --disable-domain-reliability --no-pings --no-first-run --no-default-browser-check" +
                " --disable-extensions --disable-features=msEdgeTranslate,AutofillServerCommunication,OptimizationHints,MediaRouter" +
                " --app=\"" + url + "\"";

            ProcessStartInfo psi = new ProcessStartInfo(edge, args);
            psi.UseShellExecute = false;
            Process.Start(psi);
            // the one-time page holds the document's contents: remove it once Edge has read it
            if (doc != null) { Thread.Sleep(20000); TryDelete(page); }
            return 0;
        }
        catch (Exception e)
        {
            MessageBox.Show("Office Lite could not start:\n\n" + e.Message, Title, MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }

    static readonly string[] DocTypes = { ".docx", ".xlsx", ".xlsm", ".pptx", ".odt", ".ods", ".odp", ".csv", ".txt" };
    const long MaxDoc = 100L * 1024 * 1024;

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
        FileInfo fi = new FileInfo(path);
        if (!fi.Exists) throw new FileNotFoundException("File not found:\n\n" + path);
        if (fi.Length > MaxDoc) throw new InvalidOperationException("The file is larger than 100 MB:\n\n" + path);

        byte[] bytes;
        using (FileStream fs = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
        {
            bytes = new byte[fs.Length];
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
        string[] candidates = new string[] {
            Path.Combine(pf86, @"Microsoft\Edge\Application\msedge.exe"),
            Path.Combine(pf, @"Microsoft\Edge\Application\msedge.exe"),
        };
        foreach (string c in candidates) if (File.Exists(c)) return c;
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
