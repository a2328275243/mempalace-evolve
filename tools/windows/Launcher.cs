using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Text.RegularExpressions;

[assembly: AssemblyTitle("MemPalace Evolve")]
[assembly: AssemblyCompany("DreamSeed")]
[assembly: AssemblyVersion("0.2.0.0")]

internal static class Launcher {
    // Escape quotes and trailing backslashes using Windows argv rules.
    static string Quote(string value) {
        return "\"" + Regex.Replace(value, @"(\\*)(""|$)", m =>
            m.Groups[1].Value + m.Groups[1].Value + (m.Groups[2].Value == "" ? "" : "\\\"")) + "\"";
    }

    static int Main(string[] args) {
        string exe = Assembly.GetExecutingAssembly().Location;
        string root = Path.GetDirectoryName(exe);
        string python = Path.Combine(root, "runtime", "python.exe");
        bool interactive = args.Length == 0;
        bool mcp = !interactive && args[0] == "mcp";
        int code = 1;
        try {
            if (!File.Exists(python)) throw new FileNotFoundException("Extract the complete ZIP before launching.", python);
            string module = mcp ? "mempalace_evolve.adapters.mcp_server" : "mempalace_evolve";
            string tail = interactive ? "playground" : String.Join(" ", args.Skip(mcp ? 1 : 0).Select(Quote));
            var info = new ProcessStartInfo(python, "-B -s -X utf8 -m " + module + " " + tail);
            info.UseShellExecute = false;
            var env = info.EnvironmentVariables;
            string data = env["MEMPALACE_PATH"] ?? env["MEMPALACE_ROOT"] ?? Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                "MemPalace Evolve", "Data");
            env["MEMPALACE_PATH"] = env["MEMPALACE_ROOT"] = Path.GetFullPath(data);
            env["MEMPALACE_WING"] = env["MEMPALACE_WING"] ?? "global";
            env["MEMPALACE_MODEL_DIR"] = Path.Combine(root, "models", "all-MiniLM-L6-v2");
            env["MEMPALACE_LAUNCHER"] = exe;
            env["ANONYMIZED_TELEMETRY"] = "False";
            using (var child = Process.Start(info)) {
                child.WaitForExit();
                code = child.ExitCode;
            }
        } catch (Exception e) {
            Console.Error.WriteLine("MemPalace Evolve: " + e.Message);
        }
        if (code != 0 && interactive && !Console.IsInputRedirected) {
            Console.Error.WriteLine("Check the extracted files and the Microsoft Visual C++ x64 runtime.");
            Console.Error.WriteLine("https://aka.ms/vc14/vc_redist.x64.exe");
            Console.Error.WriteLine("Press Enter to close.");
            Console.ReadLine();
        }
        return code;
    }
}
