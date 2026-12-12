// Office Lite launcher: a tiny Windows exe that carries OfficeLite.html inside itself.
// On start it copies the page to %LOCALAPPDATA%\OfficeLite and opens it in a locked-down,
// fully OFFLINE Microsoft Edge app window:
//   - its own Edge profile (your normal Edge, sync and extensions are not used)
//   - every network request goes to a dead proxy (127.0.0.1:9), so nothing can go online
//   - background services (sync, updates, telemetry, pings) are switched off
// Compiled with the C# compiler that ships with Windows (.NET Framework 4.x); no NuGet packages.
using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Windows.Forms;
using Microsoft.Win32;

[assembly: AssemblyTitle("Office Lite")]
[assembly: AssemblyDescription("Offline Word, Excel and PowerPoint")]
[assembly: AssemblyProduct("Office Lite")]
[assembly: AssemblyCompany("Office Lite")]
[assembly: AssemblyCopyright("Office Lite")]
[assembly: AssemblyVersion("1.1.0.0")]
[assembly: AssemblyFileVersion("1.1.0.0")]

static class OfficeLiteLauncher
{
    const string Title = "Office Lite";

    [STAThread]
    static int Main()
    {
        try
        {
            string dir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "OfficeLite");
            Directory.CreateDirectory(dir);
            string page = Path.Combine(dir, "OfficeLite.html");

            byte[] data = ReadResource("OfficeLite.html");
            if (!File.Exists(page) || !SameBytes(File.ReadAllBytes(page), data))
                File.WriteAllBytes(page, data);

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
            return 0;
        }
        catch (Exception e)
        {
            MessageBox.Show("Office Lite could not start:\n\n" + e.Message, Title, MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }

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
