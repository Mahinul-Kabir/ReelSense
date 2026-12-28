// ReelSense.exe: runs app.pyw inside this process, so Windows shows "ReelSense" instead of "Python".
// build.py compiles it with the C# compiler that comes with Windows.
using System;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;

static class Launcher
{
    [DllImport("kernel32", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern IntPtr LoadLibraryEx(string path, IntPtr reserved, uint flags);
    [DllImport("kernel32", CharSet = CharSet.Ansi)]
    static extern IntPtr GetProcAddress(IntPtr module, string name);
    [DllImport("user32", CharSet = CharSet.Unicode)]
    static extern int MessageBox(IntPtr owner, string text, string title, uint type);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
    delegate int PyMain(int argc, IntPtr argv);

    [STAThread]
    static int Main(string[] args)
    {
        string here = AppDomain.CurrentDomain.BaseDirectory, home = Path.Combine(here, "python");
        bool installed = Directory.Exists(home);
        try
        {
            string packages = Path.Combine(home, @"Lib\site-packages"), app = Path.Combine(here, @"app\app.pyw");
            if (installed)
            {
                Environment.SetEnvironmentVariable("PYTHONDONTWRITEBYTECODE", "1"); // Program Files is read-only
            }
            else // run from the source folder, with the Python installed on this PC
            {
                string venv = Path.Combine(here, ".venv");
                home = File.ReadAllLines(Path.Combine(venv, "pyvenv.cfg"))
                    .Select(l => l.Split(new[] { '=' }, 2)).First(p => p[0].Trim() == "home")[1].Trim();
                packages = Path.Combine(venv, @"Lib\site-packages");
                app = Path.Combine(here, "app.pyw");
            }
            // python315.dll and the like, not the smaller python3.dll
            string dll = Directory.GetFiles(home, "python3*.dll")
                .First(f => Path.GetFileNameWithoutExtension(f).Length > "python3".Length);
            // app.pyw removes these again, so programs it opens do not inherit them
            Environment.SetEnvironmentVariable("PYTHONHOME", home);
            Environment.SetEnvironmentVariable("PYTHONPATH", packages);
            Environment.SetEnvironmentVariable("PYTHONNOUSERSITE", "1");
            IntPtr python = LoadLibraryEx(dll, IntPtr.Zero, 0x1100); // the DLL's own folder and System32 only
            if (python == IntPtr.Zero) throw new Exception("Python did not load from " + home);
            var run = (PyMain)Marshal.GetDelegateForFunctionPointer(GetProcAddress(python, "Py_Main"), typeof(PyMain));

            string[] argv = new[] { "ReelSense", app }.Concat(args).ToArray();
            IntPtr list = Marshal.AllocHGlobal((argv.Length + 1) * IntPtr.Size);
            for (int i = 0; i < argv.Length; i++)
                Marshal.WriteIntPtr(list, i * IntPtr.Size, Marshal.StringToHGlobalUni(argv[i]));
            Marshal.WriteIntPtr(list, argv.Length * IntPtr.Size, IntPtr.Zero);
            return run(argv.Length, list);
        }
        catch (Exception e)
        {
            if (args.Contains("--check")) Console.Error.WriteLine(e); // the setup puts it in its log
            else
                MessageBox(IntPtr.Zero, "ReelSense could not start. " + (installed ? "Run its setup file again to repair it."
                    : "Its source folder is not complete.") + "\n\n" + e.Message, "ReelSense", 0x10);
            return 1;
        }
    }
}
