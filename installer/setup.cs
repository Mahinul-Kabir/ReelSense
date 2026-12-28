// The setup program and the uninstaller of ReelSense. build.py compiles this twice: with the app packed inside
// (ReelSense-Setup.exe) and without (Uninstall.exe, which ends up in the installed folder).
//
// It runs as the normal user. Only copying to a protected folder such as Program Files needs an administrator,
// so just that part runs again as "/worker" with Windows asking for permission. Everything that belongs to the
// user (settings, shortcuts, starting with Windows) is done without those rights.
//
// Without a window: ReelSense-Setup.exe /silent [/dir=...] [/desktop] [/autostart] [/open], Uninstall.exe /silent [/data]
using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;
using System.Security.Principal;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;

static class Setup
{
    public const string App = "ReelSense", Verb = "runas";
    const string UninstallKey = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\" + App;
    const string RunKey = @"Software\Microsoft\Windows\CurrentVersion\Run";
    // The only things this program ever creates, and so the only things it ever deletes, in the chosen folder
    static readonly string[] Parts = { "ReelSense.exe", "Uninstall.exe", "LICENSES.txt", "app", "python" };

    public static readonly string Version = Assembly.GetExecutingAssembly().GetName().Version.ToString(2);
    static readonly string Me = Assembly.GetExecutingAssembly().Location;
    static readonly string Data = Path.Combine(Folder(Environment.SpecialFolder.LocalApplicationData), App);
    static readonly string Menu = Path.Combine(Folder(Environment.SpecialFolder.Programs), App + ".lnk");
    static readonly string Desktop = Path.Combine(Folder(Environment.SpecialFolder.DesktopDirectory), App + ".lnk");

    static string Folder(Environment.SpecialFolder f) { return Environment.GetFolderPath(f); }
    static Stream Payload() { return Assembly.GetExecutingAssembly().GetManifestResourceStream("payload.zip"); }

    public static bool IsAdmin
    {
        get { using (var id = WindowsIdentity.GetCurrent()) return new WindowsPrincipal(id).IsInRole(WindowsBuiltInRole.Administrator); }
    }

    [STAThread]
    static int Main(string[] args)
    {
        Func<string, string> value = name => args.Where(a => a.StartsWith(name, StringComparison.OrdinalIgnoreCase))
            .Select(a => a.Substring(name.Length)).FirstOrDefault();
        Func<string, bool> has = name => args.Contains(name, StringComparer.OrdinalIgnoreCase);
        if (value("/worker=") != null) return Worker(value("/worker="), value("/dir="), value("/status="));

        bool uninstall;
        using (var p = Payload()) uninstall = p == null;
        if (uninstall && value("/dir=") == null)
        {
            // A running program cannot delete itself, so continue from a copy in the temporary folder and end this one.
            string folder = Path.Combine(Path.GetTempPath(), App + "-uninstall-" + Guid.NewGuid().ToString("N").Substring(0, 8));
            Directory.CreateDirectory(folder);
            string copy = Path.Combine(folder, "Uninstall.exe");
            File.Copy(Me, copy);
            Process.Start(new ProcessStartInfo(copy, Quote("/dir=" + Path.GetDirectoryName(Me)) + " "
                + string.Join(" ", args.Select(Quote))) { UseShellExecute = false, WorkingDirectory = folder });
            return 0;
        }
        string dir = value("/dir=") ?? InstalledIn() ?? Path.Combine(Folder(Environment.SpecialFolder.ProgramFiles), App);
        if (has("/silent"))
        {
            try
            {
                if (uninstall) Uninstall(dir, has("/data"), (p, t) => { });
                else
                {
                    string made = Install(dir, has("/desktop") || OnDesktop, has("/autostart") || StartsWithWindows, (p, t) => { });
                    if (has("/open")) Open(made);
                }
                return 0;
            }
            catch (Exception e)
            {
                File.WriteAllText(Path.Combine(Path.GetTempPath(), App + "-setup.log"), e.ToString());
                // An update that was refused or failed leaves the old version in place, so open that again.
                string old = has("/open") ? InstalledIn() : null;
                if (old != null) Open(Path.Combine(old, "ReelSense.exe"));
                return 1;
            }
        }
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        Application.Run(new Window(uninstall, dir));
        return 0;
    }

    static string Quote(string s) { return "\"" + s.TrimEnd('\\') + "\""; }

    // ---------- what is there already ----------
    /// The folder of an installed ReelSense, or null. A copy set up by install.py (before 3.0) does not count.
    public static string InstalledIn()
    {
        foreach (var root in new[] { Registry.LocalMachine, Registry.CurrentUser })
            using (var k = root.OpenSubKey(UninstallKey))
            {
                string dir = k == null ? null : k.GetValue("InstallLocation") as string;
                if (dir != null && File.Exists(Path.Combine(dir, "Uninstall.exe"))) return dir;
            }
        return null;
    }

    public static bool StartsWithWindows
    {
        get { using (var k = Registry.CurrentUser.OpenSubKey(RunKey)) return k != null && k.GetValue(App) != null; }
    }

    public static bool OnDesktop { get { return File.Exists(Desktop); } }

    /// The folder always ends with the name of the app, so nothing else is ever mixed with it.
    public static string Proper(string dir)
    {
        dir = Path.GetFullPath(dir.Trim().Trim('"')).TrimEnd('\\');
        return Path.GetFileName(dir).Equals(App, StringComparison.OrdinalIgnoreCase) ? dir : Path.Combine(dir + "\\", App);
    }

    static bool CanWrite(string dir)
    {
        string at = dir;
        while (!Directory.Exists(at)) { at = Path.GetDirectoryName(at); if (at == null) throw new Exception("This drive does not exist."); }
        try
        {
            string probe = Path.Combine(at, Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(probe);
            Directory.Delete(probe);
            return true;
        }
        catch (UnauthorizedAccessException) { return false; }
    }

    static bool Running
    {
        get
        {
            Mutex m;
            if (!Mutex.TryOpenExisting(App + "-single-instance", out m)) return false;
            m.Dispose();
            return true;
        }
    }

    /// Ask the running app to quit. Versions before 3.0 can hang on while a video downloads: those are ended.
    static void CloseApp(params string[] folders)
    {
        if (Running)
        {
            EventWaitHandle quit;
            if (EventWaitHandle.TryOpenExisting(App + "-quit", out quit)) { quit.Set(); quit.Dispose(); }
        }
        for (int i = 0; i < 40 && Running; i++) Thread.Sleep(200);
        if (!Running) { Thread.Sleep(300); return; }
        foreach (var p in Process.GetProcessesByName("ReelSense"))
            try
            {
                string at = Path.GetDirectoryName(p.MainModule.FileName);
                if (folders.Any(f => f != null && f.TrimEnd('\\').Equals(at, StringComparison.OrdinalIgnoreCase))) { p.Kill(); p.WaitForExit(5000); }
            }
            catch (Win32Exception) { }
            catch (InvalidOperationException) { }
        if (Running) throw new Exception("ReelSense is still open. Quit it from its icon next to the clock, then try again.");
    }

    // ---------- installing ----------
    public static string Install(string dir, bool desktop, bool autostart, Action<int, string> tell)
    {
        dir = Proper(dir);
        string old = OldCopy();
        tell(0, "Closing ReelSense");
        foreach (string left in Directory.GetDirectories(Path.GetTempPath(), App + "-uninstall-*"))
            try { Directory.Delete(left, true); } catch (Exception) { } // copies made by earlier uninstalls
        CloseApp(dir, InstalledIn(), old);
        tell(2, "Copying files");
        Protected("install", dir, p => tell(2 + p * 88 / 100, "Copying files"));
        tell(92, "Checking");
        string exe = Path.Combine(dir, "ReelSense.exe");
        Try(exe);
        tell(96, "Finishing");
        if (old != null) Adopt(old);
        Shortcut(Menu, exe);
        if (desktop) Shortcut(Desktop, exe); else File.Delete(Desktop);
        using (var k = Registry.CurrentUser.CreateSubKey(RunKey))
            if (autostart) k.SetValue(App, "\"" + exe + "\""); else k.DeleteValue(App, false);
        tell(100, "Done");
        return exe;
    }

    /// Start the new copy to see whether everything loads. More than once, as Windows may still be scanning its files.
    static void Try(string exe)
    {
        string why = "";
        for (int i = 0; i < 3; i++)
        {
            if (i > 0) Thread.Sleep(3000);
            using (var p = Process.Start(new ProcessStartInfo(exe, "--check") { UseShellExecute = false, RedirectStandardError = true }))
            {
                var said = p.StandardError.ReadToEndAsync();
                if (!p.WaitForExit(60000)) { why += "No answer\n"; try { p.Kill(); } catch (Exception) { } continue; }
                if (p.ExitCode == 0) return;
                why += "Exit code " + p.ExitCode + ": " + (said.Wait(2000) ? said.Result.Trim() : "") + "\n";
            }
        }
        throw new Exception("The installed app did not start. Windows may have blocked it.", new Exception(why)); // the reason is for the log
    }

    /// The folder of a copy that ran from its source folder (before 3.0), or null.
    static string OldCopy()
    {
        using (var k = Registry.CurrentUser.OpenSubKey(UninstallKey))
        {
            string dir = k == null ? null : k.GetValue("InstallLocation") as string;
            return dir != null && File.Exists(Path.Combine(dir, "app.pyw")) ? dir : null;
        }
    }

    /// Bring settings and summaries along from the old copy, and take it off the list of installed apps.
    static void Adopt(string old)
    {
        string from = Path.Combine(old, "data"), mark = Path.Combine(Data, "settings.json");
        if (!File.Exists(mark) && File.Exists(Path.Combine(from, "settings.json")))
        {
            foreach (string file in Directory.GetFiles(from, "*", SearchOption.AllDirectories))
            {
                string name = file.Substring(from.Length + 1);
                if (name == "settings.json" || name.StartsWith("temp\\") || name.StartsWith("log.txt")) continue;
                Directory.CreateDirectory(Path.GetDirectoryName(Path.Combine(Data, name)));
                File.Copy(file, Path.Combine(Data, name), true);
            }
            Directory.CreateDirectory(Data);
            File.Copy(Path.Combine(from, "settings.json"), mark); // last: it marks that everything has arrived
        }
        // A new installation for this user only has its entry in the same place by now
        using (var k = Registry.CurrentUser.OpenSubKey(UninstallKey))
            if (k != null && !File.Exists(Path.Combine((string)k.GetValue("InstallLocation") ?? "", "Uninstall.exe")))
                Registry.CurrentUser.DeleteSubKeyTree(UninstallKey, false);
    }

    public static void Uninstall(string dir, bool data, Action<int, string> tell)
    {
        if (!File.Exists(Path.Combine(dir, "Uninstall.exe"))) throw new Exception("ReelSense is not installed in " + dir);
        tell(5, "Closing ReelSense");
        CloseApp(dir);
        tell(20, "Removing files");
        Protected("uninstall", dir, p => tell(20 + p * 60 / 100, "Removing files"));
        foreach (string link in new[] { Menu, Desktop }) File.Delete(link);
        using (var k = Registry.CurrentUser.OpenSubKey(RunKey, true)) if (k != null) k.DeleteValue(App, false);
        Remove(Path.Combine(Path.GetTempPath(), App));
        if (data) Remove(Data);
        tell(100, "Done");
    }

    // ---------- the part that may need an administrator ----------
    static void Protected(string what, string dir, Action<int> tell)
    {
        // An entry for all users can only be changed by an administrator, wherever the files are.
        bool shared;
        using (var k = Registry.LocalMachine.OpenSubKey(UninstallKey)) shared = k != null;
        if (IsAdmin || !shared && CanWrite(dir)) { Work(what, dir, tell); return; }
        string status = Path.Combine(Path.GetTempPath(), App + "-" + Guid.NewGuid().ToString("N") + ".txt");
        try
        {
            Process p;
            try
            {
                p = Process.Start(new ProcessStartInfo(Me, "/worker=" + what + " " + Quote("/dir=" + dir) + " " + Quote("/status=" + status))
                    { UseShellExecute = true, Verb = Verb, WindowStyle = ProcessWindowStyle.Hidden });
            }
            catch (Win32Exception e)
            {
                if (e.NativeErrorCode == 1223) throw new Exception("Windows needs your permission for this. Try again and choose Yes.");
                throw;
            }
            using (p)
            {
                while (!p.WaitForExit(150)) { int n; if (int.TryParse(Read(status), out n)) tell(n); }
                if (p.ExitCode != 0) throw new Exception(Read(status) ?? "It did not work.");
            }
        }
        finally { try { File.Delete(status); } catch (IOException) { } }
    }

    static string Read(string file)
    {
        try
        {
            using (var r = new StreamReader(new FileStream(file, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete)))
                return r.ReadToEnd();
        }
        catch (IOException) { return null; }
    }

    static int Worker(string what, string dir, string status)
    {
        Action<string> write = text =>
        {
            try { using (var f = new FileStream(status, FileMode.Create, FileAccess.Write, FileShare.ReadWrite)) using (var w = new StreamWriter(f)) w.Write(text); }
            catch (IOException) { }
        };
        try { Work(what, dir, p => write(p.ToString())); return 0; }
        catch (Exception e) { write(e.Message); return 1; }
    }

    static void Work(string what, string dir, Action<int> tell)
    {
        if (Proper(dir) != dir) throw new Exception("Unexpected folder.");
        var root = IsAdmin ? Registry.LocalMachine : Registry.CurrentUser;
        if (what == "uninstall")
        {
            // The uninstaller goes last, so it can be used again if something could not be removed.
            var order = Parts.OrderBy(p => p == "Uninstall.exe").ToArray();
            for (int i = 0; i < order.Length; i++) { Remove(Path.Combine(dir, order[i])); tell((i + 1) * 100 / order.Length); }
            if (Directory.Exists(dir) && !Directory.EnumerateFileSystemEntries(dir).Any()) Directory.Delete(dir);
            root.DeleteSubKeyTree(UninstallKey, false);
            return;
        }
        string fresh = Path.Combine(dir, ".new"), old = Path.Combine(dir, ".old");
        Remove(fresh);
        Remove(old);
        long size = 0;
        try
        {
            using (var zip = new ZipArchive(Payload(), ZipArchiveMode.Read))
            {
                int n = 0, last = -1, count = zip.Entries.Count;
                foreach (var entry in zip.Entries)
                {
                    string to = Path.GetFullPath(Path.Combine(fresh, entry.FullName));
                    if (!to.StartsWith(fresh + "\\")) throw new Exception("Unexpected file.");
                    Directory.CreateDirectory(Path.GetDirectoryName(to));
                    entry.ExtractToFile(to);
                    size += entry.Length;
                    int now = ++n * 95 / count;
                    if (now != last) tell(last = now);
                }
            }
            // Everything is on the disk, so now swap it with what was there. If that fails, put it all back.
            var swapped = new List<string>();
            Directory.CreateDirectory(old);
            try
            {
                foreach (string part in Parts)
                {
                    string at = Path.Combine(dir, part);
                    Move(at, Path.Combine(old, part));
                    swapped.Add(part);
                    Move(Path.Combine(fresh, part), at);
                }
            }
            catch (Exception e)
            {
                foreach (string part in swapped)
                {
                    Remove(Path.Combine(dir, part));
                    Move(Path.Combine(old, part), Path.Combine(dir, part));
                }
                throw new Exception("A file is in use, so nothing was changed. Close ReelSense and try again. (" + e.Message + ")");
            }
        }
        finally
        {
            foreach (string f in new[] { fresh, old }) try { Remove(f); } catch (Exception) { }
        }
        using (var k = root.CreateSubKey(UninstallKey))
        {
            string exe = Path.Combine(dir, "ReelSense.exe"), remove = "\"" + Path.Combine(dir, "Uninstall.exe") + "\"";
            k.SetValue("DisplayName", App);
            k.SetValue("DisplayVersion", Version);
            k.SetValue("DisplayIcon", exe);
            k.SetValue("Publisher", "ReelSense");
            k.SetValue("InstallLocation", dir);
            k.SetValue("InstallDate", DateTime.Now.ToString("yyyyMMdd"));
            k.SetValue("UninstallString", remove);
            k.SetValue("QuietUninstallString", remove + " /silent");
            k.SetValue("EstimatedSize", (int)(size / 1024), RegistryValueKind.DWord);
            k.SetValue("NoModify", 1, RegistryValueKind.DWord);
            k.SetValue("NoRepair", 1, RegistryValueKind.DWord);
        }
        tell(100);
    }

    static void Move(string from, string to)
    {
        for (int i = 0; ; i++)
            try
            {
                if (Directory.Exists(from)) Directory.Move(from, to); else if (File.Exists(from)) File.Move(from, to);
                return;
            }
            catch (Exception) { if (i == 10) throw; Thread.Sleep(300); } // a virus scanner may still be looking at it
    }

    static void Remove(string path)
    {
        for (int i = 0; ; i++)
            try
            {
                if (Directory.Exists(path)) Directory.Delete(path, true); else if (File.Exists(path)) File.Delete(path);
                return;
            }
            catch (Exception) { if (i == 10) throw; Thread.Sleep(300); }
    }

    // ---------- shortcuts ----------
    [ComImport, Guid("00021401-0000-0000-C000-000000000046")] class ShellLink { }
    [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("000214F9-0000-0000-C000-000000000046")]
    interface IShellLink
    {
        void GetPath(IntPtr file, int n, IntPtr data, uint flags); void GetIDList(out IntPtr list); void SetIDList(IntPtr list);
        void GetDescription(IntPtr s, int n); void SetDescription([MarshalAs(UnmanagedType.LPWStr)] string s);
        void GetWorkingDirectory(IntPtr s, int n); void SetWorkingDirectory([MarshalAs(UnmanagedType.LPWStr)] string s);
        void GetArguments(IntPtr s, int n); void SetArguments([MarshalAs(UnmanagedType.LPWStr)] string s);
        void GetHotkey(out short k); void SetHotkey(short k); void GetShowCmd(out int c); void SetShowCmd(int c);
        void GetIconLocation(IntPtr s, int n, out int i); void SetIconLocation([MarshalAs(UnmanagedType.LPWStr)] string s, int i);
        void SetRelativePath([MarshalAs(UnmanagedType.LPWStr)] string s, uint r); void Resolve(IntPtr w, uint f);
        void SetPath([MarshalAs(UnmanagedType.LPWStr)] string s);
    }
    [StructLayout(LayoutKind.Sequential, Pack = 4)] struct PropertyKey { public Guid Id; public int Number; }
    [StructLayout(LayoutKind.Sequential)] struct PropVariant { public short Kind, A, B, C; public IntPtr Text, Rest; }
    [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("886d8eeb-8cf2-4446-8d02-cdba1dbdcf99")]
    interface IPropertyStore
    {
        void GetCount(out uint n); void GetAt(uint i, out PropertyKey k); void GetValue(ref PropertyKey k, out PropVariant v);
        void SetValue(ref PropertyKey k, ref PropVariant v); void Commit();
    }

    static void Shortcut(string file, string exe)
    {
        var link = (IShellLink)new ShellLink();
        link.SetPath(exe);
        link.SetArguments("--open");
        link.SetWorkingDirectory(Path.GetDirectoryName(exe));
        link.SetIconLocation(exe, 0);
        link.SetDescription("Find out which reels are worth watching");
        // The same name app.pyw uses, so that notifications are shown as ReelSense
        var key = new PropertyKey { Id = new Guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3"), Number = 5 };
        var name = new PropVariant { Kind = 31, Text = Marshal.StringToCoTaskMemUni(App + ".App") };
        var store = (IPropertyStore)link;
        store.SetValue(ref key, ref name);
        store.Commit();
        Marshal.FreeCoTaskMem(name.Text);
        ((IPersistFile)link).Save(file, true);
    }

    public static void Open(string exe)
    {
        // An app started by an administrator program would get those rights too; Explorer starts it as the normal user.
        if (IsAdmin) Process.Start("explorer.exe", "\"" + exe + "\"");
        else Process.Start(new ProcessStartInfo(exe, "--open") { UseShellExecute = false });
    }
}

class Window : Form
{
    readonly bool uninstall, dark;
    readonly Color back, soft, text, dim, line, green = Color.FromArgb(18, 163, 122);
    readonly float k; // size of the screen's scaling
    readonly Label title, info, where, status;
    readonly LinkLabel change;
    readonly CheckBox one, two;
    readonly Button go, cancel;
    string dir, exe;
    int percent = -1;
    bool busy;

    public Window(bool uninstall, string dir)
    {
        this.uninstall = uninstall;
        this.dir = dir;
        object light = Registry.GetValue(@"HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize", "AppsUseLightTheme", 1);
        dark = light is int && (int)light == 0;
        back = dark ? Color.FromArgb(27, 30, 36) : Color.White;
        soft = dark ? Color.FromArgb(38, 42, 50) : Color.FromArgb(244, 246, 248);
        line = dark ? Color.FromArgb(52, 58, 68) : Color.FromArgb(227, 231, 236);
        text = dark ? Color.FromArgb(238, 241, 245) : Color.FromArgb(21, 32, 43);
        dim = dark ? Color.FromArgb(154, 165, 179) : Color.FromArgb(92, 104, 117);
        using (var g = CreateGraphics()) k = g.DpiX / 96f;

        bool update = !uninstall && Setup.InstalledIn() != null;
        Text = uninstall ? "Uninstall ReelSense" : "ReelSense Setup";
        Icon = Icon.ExtractAssociatedIcon(Assembly.GetExecutingAssembly().Location);
        ClientSize = new Size(S(460), S(380));
        FormBorderStyle = FormBorderStyle.FixedSingle;
        MaximizeBox = false;
        StartPosition = FormStartPosition.CenterScreen;
        BackColor = back;
        ForeColor = text;
        Font = new Font("Segoe UI", 9.75f);
        DoubleBuffered = true;

        title = Put(new Label { Text = uninstall ? "Uninstall ReelSense?" : (update ? "Update ReelSense to " : "Install ReelSense ") + (uninstall ? "" : Setup.Version),
            Font = new Font("Segoe UI Semibold", 16f) }, 28, 96, 404, 36);
        info = Put(new Label { ForeColor = dim, Text = uninstall ? "The app is removed from this PC."
            : update ? "Your settings, keys and summaries stay as they are."
            : "Finds the reels your friends share, watches them for you, and tells you which are worth your time." }, 28, 134, 404, 44);
        where = Put(new Label { ForeColor = dim, AutoEllipsis = true, Visible = !uninstall, UseMnemonic = false }, 28, 188, 330, 22);
        change = Put(new LinkLabel { Text = "Change", LinkColor = green, ActiveLinkColor = green, TextAlign = ContentAlignment.TopRight,
            Visible = !uninstall && !update, LinkBehavior = LinkBehavior.HoverUnderline }, 362, 188, 70, 22);
        change.LinkClicked += (s, e) => Choose();
        one = Put(new CheckBox { Text = uninstall ? "Also delete my summaries, settings and AI keys" : "Put a shortcut on the desktop",
            Checked = !uninstall && (!update || Setup.OnDesktop) }, 28, uninstall ? 184 : 218, 404, 26);
        two = Put(new CheckBox { Text = "Start when I sign in to Windows", Visible = !uninstall, Checked = Setup.StartsWithWindows }, 28, 246, 404, 26);
        status = Put(new Label { ForeColor = dim, Visible = false }, 28, 222, 404, 60);
        go = Put(Style(new Button { Text = uninstall ? "Uninstall" : update ? "Update" : "Install" }, uninstall ? Color.FromArgb(200, 62, 55) : green, Color.White), 302, 318, 130, 38);
        cancel = Put(Style(new Button { Text = "Cancel" }, soft, text), 196, 318, 98, 38);
        go.Click += (s, e) => Go();
        cancel.Click += (s, e) => Close();
        AcceptButton = go;
        CancelButton = cancel;
        FormClosing += (s, e) => { if (busy) e.Cancel = true; }; // stopping halfway would leave an incomplete app
        ShowFolder();
    }

    int S(int n) { return (int)Math.Round(n * k); }

    T Put<T>(T c, int x, int y, int w, int h) where T : Control
    {
        c.SetBounds(S(x), S(y), S(w), S(h));
        Controls.Add(c);
        return c;
    }

    Button Style(Button b, Color fill, Color words)
    {
        b.FlatStyle = FlatStyle.Flat;
        b.FlatAppearance.BorderSize = 0;
        b.BackColor = fill;
        b.ForeColor = words;
        b.Font = new Font("Segoe UI Semibold", 9.75f);
        return b;
    }

    void ShowFolder()
    {
        try { dir = Setup.Proper(dir); } catch (Exception) { }
        where.Text = "Folder: " + dir;
    }

    void Choose()
    {
        using (var d = new FolderBrowserDialog { Description = "Choose where to install ReelSense. A ReelSense folder is made there." })
            if (d.ShowDialog(this) == DialogResult.OK) { dir = d.SelectedPath; ShowFolder(); }
    }

    void Go()
    {
        if (exe != null) { Setup.Open(exe); Close(); return; }
        if (uninstall && percent == 100) { Close(); return; }
        busy = true;
        foreach (Control c in new Control[] { where, change, one, two, cancel }) c.Visible = false;
        go.Enabled = false;
        go.Visible = false;
        status.ForeColor = dim;
        status.Visible = true;
        percent = 0;
        Invalidate();
        bool a = one.Checked, b = two.Checked;
        var work = new Thread(() =>
        {
            string problem = null, made = null;
            Action<int, string> tell = (n, words) => BeginInvoke((Action)(() => { percent = n; status.Text = words; Invalidate(); }));
            try { if (uninstall) Setup.Uninstall(dir, a, tell); else made = Setup.Install(dir, a, b, tell); }
            catch (Exception e) { problem = e.Message; }
            BeginInvoke((Action)(() => Done(made, problem)));
        });
        work.SetApartmentState(ApartmentState.STA); // for the shortcuts
        work.IsBackground = true;
        work.Start();
    }

    void Done(string made, string problem)
    {
        busy = false;
        go.Enabled = go.Visible = true;
        if (problem != null)
        {
            percent = -1;
            title.Text = "That did not work";
            info.Text = "";
            status.Text = problem;
            status.ForeColor = dark ? Color.FromArgb(242, 154, 148) : Color.FromArgb(163, 58, 52);
            go.Text = "Try again";
            cancel.Visible = true;
        }
        else
        {
            exe = made;
            percent = 100;
            status.Visible = false;
            title.Text = uninstall ? "ReelSense was removed" : "ReelSense is ready";
            info.Text = uninstall ? "If you added its extension to Chrome or Edge, you can remove it on the extensions page."
                : "Rest your mouse on the right edge of the screen to open it, or use its icon next to the clock.";
            go.Text = uninstall ? "Close" : "Open ReelSense";
        }
        go.Focus();
        Invalidate();
    }

    protected override void OnPaint(PaintEventArgs e)
    {
        var g = e.Graphics;
        g.SmoothingMode = SmoothingMode.AntiAlias;
        var spot = new RectangleF(S(28), S(30), S(52), S(52));
        using (var b = new LinearGradientBrush(spot, Color.FromArgb(28, 194, 147), Color.FromArgb(11, 125, 110), 45f)) g.FillEllipse(b, spot);
        g.FillPolygon(Brushes.White, new[] { new PointF(.40f, .30f), new PointF(.40f, .70f), new PointF(.73f, .50f) }
            .Select(p => new PointF(spot.X + p.X * spot.Width, spot.Y + p.Y * spot.Height)).ToArray());
        if (percent < 0) return;
        var bar = new RectangleF(S(28), S(200), S(404), S(6));
        using (var b = new SolidBrush(line)) Round(g, b, bar);
        if (percent > 1) using (var b = new SolidBrush(green)) Round(g, b, new RectangleF(bar.X, bar.Y, bar.Width * percent / 100f, bar.Height));
    }

    static void Round(Graphics g, Brush b, RectangleF r)
    {
        using (var p = new GraphicsPath())
        {
            float d = Math.Min(r.Height, r.Width);
            p.AddArc(r.X, r.Y, d, r.Height, 90, 180);
            p.AddArc(r.Right - d, r.Y, d, r.Height, 270, 180);
            p.CloseFigure();
            g.FillPath(b, p);
        }
    }
}
