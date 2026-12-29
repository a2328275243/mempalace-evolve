using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;

[assembly: AssemblyTitle("MemPalace Evolve")]
[assembly: AssemblyCompany("DreamSeed")]
[assembly: AssemblyVersion("0.5.2.0")]

internal static class Launcher {
    private static readonly string Exe = Assembly.GetExecutingAssembly().Location;
    private static readonly string Root = Path.GetDirectoryName(Exe);
    private static readonly string Python = Path.Combine(Root, "runtime", "python.exe");

    internal static string DataDirectory {
        get {
            string value = Environment.GetEnvironmentVariable("MEMPALACE_PATH") ??
                Environment.GetEnvironmentVariable("MEMPALACE_ROOT") ??
                Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                    "MemPalace Evolve", "Data");
            return Path.GetFullPath(value);
        }
    }

    internal static string Wing {
        get { return Environment.GetEnvironmentVariable("MEMPALACE_WING") ?? "global"; }
    }

    // Escape quotes and trailing backslashes using Windows argv rules.
    private static string Quote(string value) {
        return "\"" + Regex.Replace(value, @"(\\*)(""|$)", m =>
            m.Groups[1].Value + m.Groups[1].Value + (m.Groups[2].Value == "" ? "" : "\\\"")) + "\"";
    }

    private static ProcessStartInfo PythonModule(string module, string tail) {
        if (!File.Exists(Python))
            throw new FileNotFoundException("找不到运行环境。请完整解压安装包后重试。", Python);
        var info = new ProcessStartInfo(Python, "-B -s -X utf8 -m " + module + " " + tail);
        info.UseShellExecute = false;
        var env = info.EnvironmentVariables;
        env["MEMPALACE_PATH"] = env["MEMPALACE_ROOT"] = DataDirectory;
        env["MEMPALACE_WING"] = Wing;
        env["MEMPALACE_MODEL_DIR"] = Path.Combine(Root, "models", "all-MiniLM-L6-v2");
        env["MEMPALACE_ZH_MODEL_DIR"] = Path.Combine(Root, "models", "bge-small-zh-v1.5");
        env["MEMPALACE_RERANKER_DIR"] = Path.Combine(Root, "models", "mmarco");
        env["MEMPALACE_LAUNCHER"] = Exe;
        env["ANONYMIZED_TELEMETRY"] = "False";
        return info;
    }

    internal static ProcessStartInfo Worker() {
        var info = PythonModule("mempalace_evolve.desktop", "");
        info.EnvironmentVariables["MEMPALACE_LAUNCHER"] = Path.Combine(Root, "MemPalace-CLI.exe");
        info.WorkingDirectory = Root;
        info.CreateNoWindow = true;
        info.RedirectStandardInput = info.RedirectStandardOutput = info.RedirectStandardError = true;
        info.StandardOutputEncoding = info.StandardErrorEncoding = new UTF8Encoding(false);
        return info;
    }

#if !CLI
    [DllImport("kernel32.dll")]
    private static extern bool AttachConsole(int processId);
    [DllImport("kernel32.dll")]
    private static extern IntPtr GetStdHandle(int handle);
#endif

    [STAThread]
    private static int Main(string[] args) {
        try {
#if !CLI
            if (args.Length == 0) return DesktopApp.Run();
            // GUI executables have no inherited console. Keep existing stdio pipes
            // intact for MCP clients and callers that capture the command output.
            IntPtr stdout = GetStdHandle(-11);
            if (stdout == IntPtr.Zero || stdout == new IntPtr(-1)) AttachConsole(-1);
#else
            if (args.Length == 0) args = new[] { "playground" };
#endif
            bool mcp = args[0] == "mcp";
            string module = mcp ? "mempalace_evolve.adapters.mcp_server" : "mempalace_evolve";
            string tail = String.Join(" ", args.Skip(mcp ? 1 : 0).Select(Quote));
            var info = PythonModule(module, tail);
#if !CLI
            info.CreateNoWindow = Console.IsOutputRedirected;
            // A windowless process does not automatically pass its standard
            // handles to the console child. Request explicit handles and
            // forward stdout verbatim, including the MCP JSON-lines stream.
            info.RedirectStandardOutput = info.CreateNoWindow;
#endif
            using (var child = Process.Start(info)) {
                if (info.RedirectStandardOutput)
                    child.StandardOutput.BaseStream.CopyTo(Console.OpenStandardOutput());
                child.WaitForExit();
                return child.ExitCode;
            }
        } catch (Exception e) {
#if !CLI
            if (args.Length == 0) {
                System.Windows.MessageBox.Show("无法启动记忆库。\n\n" + e.Message,
                    "MemPalace Evolve", System.Windows.MessageBoxButton.OK, System.Windows.MessageBoxImage.Error);
                return 1;
            }
#endif
            Console.Error.WriteLine("MemPalace Evolve: " + e.Message);
            return 1;
        }
    }
}
