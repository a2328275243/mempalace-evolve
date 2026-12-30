// Compile in a test copy of the Windows kit with the desktop references and
// resources, adding Smoke.cs and replacing /target:winexe /main:Launcher
// with /target:exe /main:Smoke. The release builder does not ship this host.
using System;
using System.Diagnostics;
using System.IO;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;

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

    private static T Find<T>(DependencyObject parent, Func<T,bool> match) where T : FrameworkElement {
        var item = parent as T;
        if (item != null && match(item)) return item;
        for (int i=0; i<VisualTreeHelper.GetChildrenCount(parent); i++) {
            var found=Find<T>(VisualTreeHelper.GetChild(parent,i),match);
            if (found!=null) return found;
        }
        return null;
    }
    private static T Widget<T>(string name) where T:FrameworkElement {
        return Find<T>(Control<ContentControl>("FeatureHost"),w=>w.Name==name);
    }
    private static bool Contains(string text) {
        return Find<TextBlock>(Control<ContentControl>("FeatureHost"),w=>w.Text.Contains(text))!=null;
    }
    private static async Task ManagementPages() {
        await Invoke("InsightButton");
        await Until("timeline and provenance",()=>Ready("NewButton") && Contains(First) && Widget<Button>("MarkUseful")!=null);
        Widget<Button>("MarkUseful").RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
        await Until("feedback applied",()=>Ready("NewButton") && Contains("有用反馈"));
        await Invoke("AllButton");
        await Until("return to edited note",()=>Ready("NewButton") && Detail(Edited));
        await Invoke("HistoryButton");
        await Until("old version visible",()=>Ready("NewButton") && Contains(First));
        await Invoke("EvolutionButton");
        await Until("evolution preview",()=>Ready("NewButton") && Contains("优先收藏"));
        await Invoke("TrashButton");
        await Until("trash",()=>Ready("NewButton") && Contains("回收站是空的"));
        await Invoke("ClientsButton");
        await Until("five client targets",()=>Ready("NewButton") && Contains("Claude Desktop") &&
            Contains("Cursor") && Contains("Codex") && Contains("Claude Code") && Contains("Copilot"));
        await Invoke("GraphButton");
        await Until("graph loaded",()=>Ready("NewButton") && Widget<Button>("AddRelation")!=null);
        Widget<Button>("AddRelation").RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
        await Until("graph editor",()=>Widget<TextBox>("GraphSubject")!=null);
        Widget<TextBox>("GraphSubject").Text="订单";
        Widget<TextBox>("GraphRelation").Text="使用";
        Widget<TextBox>("GraphObject").Text="PostgreSQL";
        Widget<Button>("SaveRelation").RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
        await Until("graph edge and linked memory",()=>Ready("NewButton") && Contains("1 条关联") && Contains(Edited));
        await Invoke("DocumentsButton");
        await Until("document queue",()=>Ready("NewButton") && Widget<Button>("PickDocuments")!=null);
        await Invoke("HomeButton");
        await Until("dashboard totals",()=>Ready("NewButton") && Count(2) && Contains("分类分布") && Contains("近 7 天趋势"));
        await Invoke("HandoffButton");
        await Until("handoff editor",()=>Ready("NewButton") && Widget<TextBox>("State_goal")!=null);
        Widget<TextBox>("State_goal").Text="核对年度订单";
        Widget<TextBox>("State_next_steps").Text="复查第二批";
        Widget<Button>("SaveHandoff").RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
        await Until("handoff saved",()=>Ready("NewButton") && Contains("复查第二批"));
        Widget<Button>("PreviewContext").RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
        await Until("resume preview",()=>Ready("NewButton") && Contains("核对年度订单"));
        await Invoke("ReviewButton");
        await Until("review queue",()=>Ready("NewButton") && Contains("逐条核对记忆"));
        await Invoke("ProjectsButton");
        await Until("project editor",()=>Ready("NewButton") && Widget<TextBox>("NewProjectName")!=null);
        Widget<TextBox>("NewProjectName").Text="独立演示组";
        Widget<Button>("CreateProject").RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
        await Until("empty private project",()=>Ready("NewButton") && Count(0) && Control<TextBlock>("ProjectScope").Text.Contains("隔离"));
        await Invoke("HandoffButton");
        await Until("private handoff",()=>Ready("NewButton") && Widget<TextBox>("State_goal")!=null && !Contains("核对年度订单"));
        await Invoke("ProjectsButton");
        await Until("project list",()=>Ready("NewButton") && Widget<TextBox>("NewProjectName")!=null);
        Find<Button>(Control<ContentControl>("FeatureHost"),b=>Equals(b.Tag,"desktop-test")).RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
        await Until("project switched back",()=>Ready("NewButton") && Count(2));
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
        await Invoke("KeywordButton");
        await Search("没有这样的关键词-xyz", 0);
        await Search("PostgreSQL", 1);
        await Invoke("Bm25Button");
        await Until("BM25 search", () => Ready("NewButton") && Count(1) && Detail(First) &&
            Ready("MatchText") && Control<TextBlock>("MatchText").Text.Contains("BM25"));
        await Invoke("HybridButton");
        await Until("hybrid reranking", () => Ready("NewButton") && Detail(First) &&
            Ready("MatchScores") && Control<TextBlock>("MatchScores").Text.Contains("重排分"));
        bool deep=Ready("DeepButton");
        if (deep) {
            await Invoke("DeepButton");
            await Until("deep reranking or explicit offline fallback", () => Ready("NewButton") && Detail(First) &&
                (Control<TextBlock>("MatchScores").Text.Contains("交叉编码") || Control<TextBlock>("SortLabel").Text.Contains("未启用深度模型")));
        }
        await Invoke("SemanticButton");
        await Until("semantic search", () => Ready("NewButton") && Count(1) && Detail(First));
        if(Environment.GetEnvironmentVariable("MEMPALACE_EMBEDDING_BACKEND")!="hash") {
            Control<TextBox>("SearchBox").Text="订单存在哪一种数据库里";
            await Until("Chinese BGE retrieval", () => Ready("NewButton") && Detail(First) &&
                Control<TextBlock>("MatchText").Text.Contains("中文 BGE"));
            if (deep) {
                await Invoke("DeepButton");
                await Until("Chinese cross-encoder evidence", () => Ready("NewButton") && Detail(First) &&
                    Control<TextBlock>("MatchScores").Text.Contains("交叉编码"));
            }
            Control<TextBox>("SearchBox").Text="PostgreSQL";
        }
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
        await ManagementPages();
        await Invoke("AllButton");
        await Until("all records survived restart", () => Count(2));
        await Invoke("BackupButton");
        await Until("backup options", () => Ready("ImportButton") && Ready("ExportButton") &&
            Ready("FullBackupButton") && Ready("RestoreFullButton"));
        await Invoke("CloseOverlay");
        await Invoke("SettingsButton");
        await Until("cache control present", () => Ready("ClearCacheButton"));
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
        foreach (var name in new[]{"HOME","USERPROFILE","CODEX_HOME","CLAUDE_CONFIG_DIR","COPILOT_HOME"})
            Environment.SetEnvironmentVariable(name,dir);
        Environment.SetEnvironmentVariable("APPDATA",Path.Combine(dir,"AppData"));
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
            System.Threading.Thread.Sleep(2000);
            // The shared process releases its last database handle after an idle interval.
            for(int i=0;i<30;i++) {
                try { Directory.Delete(dir, true); break; }
                catch (IOException ex) { if(i==29) Console.Error.WriteLine(ex.Message); }
                catch (UnauthorizedAccessException ex) { if(i==29) Console.Error.WriteLine(ex.Message); }
                System.Threading.Thread.Sleep(250);
            }
        }
        return status;
    }
}
