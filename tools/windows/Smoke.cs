// Compile in a test copy of the Windows kit with the desktop references and
// resources, adding Smoke.cs and replacing /target:winexe /main:Launcher
// with /target:exe /main:Smoke. The release builder does not ship this host.
using System;
using System.Diagnostics;
using System.IO;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;

internal static class Smoke {
    private const string First = "订单数据库使用 PostgreSQL。";
    private const string Edited = "订单数据库使用 PostgreSQL，备份保留三十天。";
    private const string Other = "会议安排在周五上午。";
    private static Window view;

    private static T Control<T>(string name) where T : FrameworkElement {
        var control = view.FindName(name) as T;
        if (control == null) throw new InvalidOperationException("Missing control: " + name);
        return control;
    }

    private static bool Ready(string name) {
        var control = Control<FrameworkElement>(name);
        return control.IsVisible && control.IsEnabled;
    }

    private static bool Count(int expected) {
        return Control<TextBlock>("CountLabel").Text.Trim() == expected.ToString();
    }

    private static bool Detail(string content) {
        return Ready("DetailContent") && Control<TextBlock>("DetailContent").Text == content;
    }

    private static async Task Until(string step, Func<bool> done) {
        var elapsed = Stopwatch.StartNew();
        do {
            // Give the async handler and bindings a dispatcher turn before checking.
            await Task.Delay(80);
            if (done()) {
                Console.WriteLine("PASS " + step);
                return;
            }
        } while (elapsed.Elapsed < TimeSpan.FromSeconds(60));
        throw new TimeoutException(step + " (count=" + Control<TextBlock>("CountLabel").Text +
            ", message=" + Control<TextBlock>("ToastText").Text + ")");
    }

    private static async Task Invoke(string name) {
        await Until("available " + name, () => Ready(name));
        Control<Button>(name).RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
    }

    private static async Task Open(int expected) {
        view = new DesktopApp().View;
        view.ShowInTaskbar = false;
        view.ShowActivated = false;
        view.WindowStartupLocation = WindowStartupLocation.Manual;
        view.Left = view.Top = -30000;
        view.Show();
        await Until("loaded " + expected, () => Ready("NewButton") && Count(expected));
    }

    private static async Task Save(string content, int expected) {
        await Until("editor opened", () => Ready("EditorContent"));
        Control<TextBox>("EditorContent").Text = content;
        await Invoke("SaveButton");
        await Until("saved " + expected, () => Count(expected) && Detail(content) && Ready("EditButton"));
    }

    private static async Task Search(string query, int expected) {
        await Until("search available", () => Ready("SearchBox"));
        Control<TextBox>("SearchBox").Text = query;
        await Until("search results " + expected, () => Count(expected) && (expected == 0 || Detail(First)));
    }

    private static async Task Exercise() {
        await Open(0);
        await Invoke("NewButton");
        await Save(Other, 1);
        await Invoke("NewButton");
        await Save(First, 2);
        await Search("没有这样的关键词-xyz", 0);
        await Search("PostgreSQL", 1);
        await Invoke("SemanticButton");
        await Until("semantic search", () => Ready("NewButton") && Count(1) && Detail(First));
        await Invoke("KeywordButton");
        await Until("keyword mode", () => Ready("NewButton") && Count(1));
        await Search("", 2);
        await Invoke("EditButton");
        await Until("edit prefilled", () => Control<TextBox>("EditorContent").Text == First);
        await Save(Edited, 2);
        await Invoke("StarButton");
        await Invoke("FavoritesButton");
        await Until("only favorite", () => Count(1) && Detail(Edited));
        view.Close();
        await Until("first session closed", () => !view.IsVisible);

        // A new desktop instance starts a new Python process against the same data.
        await Open(2);
        await Invoke("FavoritesButton");
        await Until("favorite survived restart", () => Count(1) && Detail(Edited));
        await Invoke("AllButton");
        await Until("all records survived restart", () => Count(2));
        await Invoke("BackupButton");
        await Until("backup options", () => Ready("ImportButton") && Ready("ExportButton"));
        await Invoke("CloseOverlay");
        await Invoke("SettingsButton");
        await Invoke("HealthButton");
        await Until("health check passed", () => Ready("DialogFeedback") &&
            Control<TextBlock>("DialogFeedback").Text.Contains("全部通过"));
        await Invoke("CloseOverlay");
        await Until("returned to library", () => Ready("NewButton"));
        view.Close();
        await Until("second session closed", () => !view.IsVisible);
    }

    [STAThread]
    public static int Main() {
        var dir = Path.Combine(Path.GetTempPath(), "MemPalace 界面测试 " + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(dir);
        Console.WriteLine("Test directory: " + dir);
        Environment.SetEnvironmentVariable("MEMPALACE_ROOT", dir);
        Environment.SetEnvironmentVariable("MEMPALACE_PATH", dir);
        Environment.SetEnvironmentVariable("MEMPALACE_WING", "desktop-test");
        Environment.SetEnvironmentVariable("MEMPALACE_ADAPTIVE_BASELINES_PATH", Path.Combine(dir, "baseline.json"));
        var app = new Application { ShutdownMode = ShutdownMode.OnExplicitShutdown };
        app.Startup += async delegate {
            try {
                await Exercise();
                Console.WriteLine("PASS desktop regression");
                app.Shutdown(0);
            } catch (Exception ex) {
                Console.Error.WriteLine(ex);
                app.Shutdown(1);
            }
        };
        int status = app.Run();
        if (status == 0) {
            try { Directory.Delete(dir, true); }
            catch (IOException ex) { Console.Error.WriteLine(ex.Message); }
            catch (UnauthorizedAccessException ex) { Console.Error.WriteLine(ex.Message); }
        }
        return status;
    }
}
