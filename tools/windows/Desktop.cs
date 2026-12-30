using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Input;
using System.Windows.Markup;
using System.Windows.Media;
using System.Windows.Threading;
using Microsoft.Win32;
using Map = System.Collections.Generic.Dictionary<string, object>;

internal sealed partial class DesktopApp {
    internal readonly Window View;
    private readonly Bridge db = new Bridge();
    private readonly DispatcherTimer searchTimer = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(320) };
    private readonly DispatcherTimer toastTimer = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(3300) };
    private readonly List<string> rooms = new List<string>();
    private const int PageSize = 40;
    private bool busy, editing, starred, initialized, ignoreSearch, closed;
    private string searchMode = "hybrid";
    private Map evidence = new Map();
    private string room = "", editId = "", original = "", selected = "", editVersion = "";
    private int offset, total, count;
    private Map current;
    private readonly List<Button> rows = new List<Button>();
    private static readonly string[] palette = { "#188C7E", "#C57C42", "#687FD2", "#9570B9", "#B65C76", "#709252" };

    internal static int Run() {
        string key = Path.GetFullPath(Launcher.DataDirectory).TrimEnd('\\').ToUpperInvariant();
        string id = Convert.ToBase64String(System.Security.Cryptography.SHA256.Create()
            .ComputeHash(System.Text.Encoding.UTF8.GetBytes(key))).Replace('\\','_');
        bool first;
        using (var handle = new Mutex(true, @"Local\MemPalaceEvolve-" + id, out first)) {
            if (!first) {
                MessageBox.Show("此记忆库已打开，请切换到已有的 MemPalace 窗口。", "MemPalace Evolve");
                return 0;
            }
            var app = new Application();
            var desktop = new DesktopApp();
            return app.Run(desktop.View);
        }
    }

    private T Element<T>(string id) where T : FrameworkElement { return (T)View.FindName(id); }
    private Button Btn(string id) { return Element<Button>(id); }
    private TextBox Input(string id) { return Element<TextBox>(id); }
    private TextBlock Label(string id) { return Element<TextBlock>(id); }
    private void Show(string id, bool value) {
        Element<FrameworkElement>(id).Visibility = value ? Visibility.Visible : Visibility.Collapsed;
    }
    private bool Visible(string id) { return Element<FrameworkElement>(id).Visibility == Visibility.Visible; }
    private void Enable(string id, bool value) { Element<FrameworkElement>(id).IsEnabled = value; }
    private static Brush Color(string hex) {
        var b = (SolidColorBrush)new BrushConverter().ConvertFromString(hex);
        b.Freeze();
        return b;
    }
    private static string Str(Map item, string key) {
        return item != null && item.ContainsKey(key) ? Convert.ToString(item[key]) : "";
    }
    private static IEnumerable<string> Tags(Map row) {
        return ((System.Collections.IEnumerable)row["tags"]).Cast<object>().Select(t => Convert.ToString(t));
    }
    private static string RoomName(string value) {
        switch(value) {
          case "general": return "常规";
          case "playground": return "交互记录";
          default: return value;
        }
    }
    private static string Stamp(Map row, bool full = false) {
        DateTime time;
        if (!DateTime.TryParse(Str(row, "updated"), out time)) return "时间未知";
        time = time.ToLocalTime();
        if (full) return time.ToString("yyyy/MM/dd HH:mm");
        return time.Date == DateTime.Today ? time.ToString("HH:mm") : time.ToString(time.Year == DateTime.Now.Year ? "MM/dd" : "yyyy/MM/dd");
    }
    private void Paint(Button button, bool active) {
        button.Background = Color(active ? "#215255" : "#00000000");
        button.Foreground = Color(active ? "#77ECD0" : "#D4E5E6");
        button.FontWeight = active ? FontWeights.SemiBold : FontWeights.Normal;
    }

    internal DesktopApp() {
        using (var stream = Assembly.GetExecutingAssembly().GetManifestResourceStream("Main.xaml"))
            View = (Window)XamlReader.Load(stream);
        View.MaxHeight = Math.Max(View.MinHeight, SystemParameters.WorkArea.Height);
        View.Height = Math.Min(View.Height, Math.Max(View.MinHeight, SystemParameters.WorkArea.Height - 32));
        View.Width = Math.Min(View.Width, Math.Max(View.MinWidth, SystemParameters.WorkArea.Width - 30));
        BindManager();
        string modelDir=Path.Combine(Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location),"models","mmarco");
        bool deepAvailable=File.Exists(Path.Combine(modelDir,"model_quint8_avx2.onnx")) &&
            File.Exists(Path.Combine(modelDir,"tokenizer.json"));
        Show("DeepButton",deepAvailable);
        if(!deepAvailable) View.Title += " Lite";
        Btn("ClearCacheButton").Click += async delegate {
            if(!Confirm("清理此数据目录下各分组的检索缓存？保留记忆、图谱与历史版本。下次中文检索需要重新建立索引。"))return;
            await Execute("清理缓存",async ()=>{
                var reply=await db.Send(new {op="clear_vector_cache"});
                if(page=="") ResetFilter(room,starred);
                Feedback(Str(reply,"message"));
            });
        };
        View.Loaded += delegate { OpenFeature("Home"); };
        View.Closing += (s,e) => {
            if (busy) { Toast("操作正在进行，请稍后关闭。"); e.Cancel = true; }
            else if(!LeaveHandoff()) e.Cancel=true;
            else if (editing && !MayDiscard()) e.Cancel = true;
        };
        View.Closed += delegate {
            closed = true;
            searchTimer.Stop(); toastTimer.Stop();
            db.Dispose();
        };
        View.PreviewKeyDown += KeyDown;
        toastTimer.Tick += delegate { toastTimer.Stop(); Show("Toast", false); };
        searchTimer.Tick += delegate { if (!busy) { searchTimer.Stop(); if (!editing) Search(); } };
        Input("SearchBox").TextChanged += delegate {
            bool any = Input("SearchBox").Text.Length > 0;
            Show("SearchHint", !any); Show("ClearButton", any);
            searchTimer.Stop();
            if (!ignoreSearch) searchTimer.Start();
        };
        Input("EditorContent").TextChanged += delegate {
            int length = Input("EditorContent").Text.Length;
            Label("LengthLabel").Text = length.ToString("N0") + " 字";
            Show("ContentHint", length == 0);
        };
        Input("EditorTags").TextChanged += delegate { Show("TagsHint", Input("EditorTags").Text.Length == 0); };
        Btn("NewButton").Click += delegate { NewNote(); };
        Btn("EditButton").Click += delegate { Edit(current); };
        Btn("SaveButton").Click += delegate { Save(); };
        Btn("CancelButton").Click += delegate { Cancel(); };
        Btn("ChooseRoom").Click += delegate { PickRoom(); };
        Btn("StarButton").Click += delegate { Favorite(); };
        Btn("DeleteButton").Click += delegate { Delete(); };
        Btn("CopyButton").Click += delegate { Copy(Str(current, "content")); };
        Btn("AllButton").Click += delegate { Browse("", false); };
        Btn("FavoritesButton").Click += delegate { Browse("", true); };
        Btn("RefreshButton").Click += delegate { RefreshCurrent(); };
        Btn("KeywordButton").Click += delegate { ChangeMode("keyword"); };
        Btn("HybridButton").Click += delegate { ChangeMode("hybrid"); };
        Btn("DeepButton").Click += delegate { ChangeMode("deep"); };
        Btn("Bm25Button").Click += delegate { ChangeMode("bm25"); };
        Btn("SemanticButton").Click += delegate { ChangeMode("semantic"); };
        Btn("ClearButton").Click += delegate { Input("SearchBox").Clear(); Input("SearchBox").Focus(); };
        Btn("NextButton").Click += delegate { offset += PageSize; Reload(); };
        Btn("PrevButton").Click += delegate { offset = Math.Max(0, offset - PageSize); Reload(); };
        Btn("WelcomeImport").Click += delegate { OpenFeature("Documents"); };
        Btn("WelcomeAction").Click += delegate {
            if (!initialized) OpenFeature("Home");
            else if (EmptyLibrary()) Edit(null);
            else Browse("", false);
        };
        Btn("BackupButton").Click += delegate { Dialog(true); };
        Btn("SettingsButton").Click += delegate { Dialog(false); };
        Btn("CloseOverlay").Click += delegate { CloseDialog(); };
        Btn("FolderButton").Click += delegate {
            try { Process.Start(new ProcessStartInfo(Launcher.DataDirectory) { UseShellExecute = true }); }
            catch (Exception ex) { Feedback("无法打开目录。" + ex.Message, true); }
        };
        Btn("McpButton").Click += delegate {
            var config = new { mcpServers = new { mempalace = new {
                command = Path.Combine(Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location), "MemPalace-CLI.exe"), args = new[] {"mcp"},
                env = new { MEMPALACE_PATH = Launcher.DataDirectory, MEMPALACE_WING = projectName }
            } } };
            Copy(new JavaScriptSerializer().Serialize(config));
        };
        Btn("HealthButton").Click += async delegate {
            Feedback("正在检查本机环境，首次加载模型可能需要几秒钟。");
            await Execute("运行自检", async () => Feedback(Str(await db.Send(new {op="health"}), "message")));
        };
        Btn("ExportButton").Click += delegate { Export(); };
        Btn("ImportButton").Click += delegate { Import(); };
        ModeColors();
        Paint(Btn("AllButton"), true);
        Controls();
    }

    private void KeyDown(object sender, KeyEventArgs e) {
        if (busy) return;
        if (Visible("Overlay")) {
            if (e.Key == Key.Escape) { CloseDialog(); e.Handled = true; }
            return;
        }
        if (e.Key == Key.Escape && editing) { Cancel(); e.Handled = true; }
        if (e.Key == Key.Enter && Input("SearchBox").IsKeyboardFocused) {
            searchTimer.Stop(); Search(); e.Handled = true;
        }
        if (Keyboard.Modifiers != ModifierKeys.Control) return;
        if (e.Key == Key.N && Btn("NewButton").IsEnabled) { NewNote(); e.Handled = true; }
        if (e.Key == Key.S && editing) { Save(); e.Handled = true; }
        if (e.Key == Key.F && !editing) {
            if (page != "") Browse("",false);
            Input("SearchBox").Focus(); Input("SearchBox").SelectAll(); e.Handled = true;
        }
    }
    private void Controls() {
        bool modal = Visible("Overlay");
        Enable("NewButton", initialized && !editing && !busy);
        Enable("Sidebar", !busy && !editing && !modal);
        Enable("RefreshButton", !editing && !busy);
        Enable("HeaderImport", initialized && !editing && !busy);
        Enable("FeatureHost", !busy && !modal);
        Enable("SearchPanel", initialized && !editing);
        Enable("ListPanel", !busy && !editing);
        Enable("Detail", !busy);
        Enable("Editor", !busy);
        Enable("Welcome", !busy);
        Enable("Overlay", !busy);
        Enable("Workspace", !modal);
    }
    private async Task Execute(string action, Func<Task> work) {
        if (busy || closed) return;
        busy = true;
        Controls();
        Label("StatusLabel").Text = trackQuery ? "检索中…" : "处理中…";
        try { await work(); }
        catch (Exception ex) {
            string message = action + "失败。" + ex.Message;
            if (Visible("Overlay")) Feedback(message, true);
            else if (!initialized) {
                SwitchPage("");
                Show("Loading", false); Show("Welcome", true); Show("WelcomeImport", false);
                Label("WelcomeTitle").Text = "暂时无法打开记忆库";
                Label("WelcomeText").MaxWidth = 460;
                Label("WelcomeText").TextWrapping = TextWrapping.Wrap;
                Label("WelcomeText").Text = ex.Message;
                Btn("WelcomeAction").Content = "重新连接";
            } else if (page!="" && action=="加载"+headings[page]) {
                Present(Stack(Blank("未能加载此页面",ex.Message,"\uE7BA"),
                    ActionButton("重试",RefreshCurrent)));
            } else Toast(message, true);
        } finally {
            busy = false;
            Controls();
            Label("StatusLabel").Text = initialized ? "本地服务" : "连接失败";
            Element<System.Windows.Shapes.Ellipse>("StatusDot").Fill = Color(initialized ? "#57D8B4" : "#FC906D");
        }
    }

    private void ModeColors() {
        foreach(string key in new[]{"Hybrid","Deep","Semantic","Bm25","Keyword"}) {
            bool active=searchMode==key.ToLowerInvariant();
            var btn=Btn(key+"Button");
            Paint(btn,active);
            btn.Foreground=Color(active ? "#087769" : "#425857");
            if(active)btn.Background=Brushes.White;
        }
        Label("SearchHint").Text = searchMode=="deep" ? "输入完整问题，按相关度动态精排" :
            searchMode=="hybrid" ? "输入问题、关键词或设备型号" :
            searchMode=="semantic" ? "描述你要找的内容，按含义搜索" :
            searchMode=="bm25" ? "按关键字、数字或完整型号排序" : "精确查找正文、分类或标签";
    }
    private void ChangeMode(string value) {
        searchMode = value; ModeColors();
        if (Input("SearchBox").Text.Length > 0) {
            searchTimer.Stop();
            if (busy) searchTimer.Start(); else Search();
        }
        Input("SearchBox").Focus();
    }
    private void ResetFilter(string category, bool favorites) {
        room = category; starred = favorites; offset = 0;
        ignoreSearch = true; Input("SearchBox").Clear(); ignoreSearch = false;
        searchTimer.Stop();
    }
    private void Browse(string category, bool favorites) {
        if(!LeaveHandoff())return;
        SwitchPage("");
        ResetFilter(category, favorites); Reload();
    }
    private async void Reload() { await Execute("加载", () => LoadPage("")); }
    private void Search() { if(page != "")return; offset = 0; trackQuery = true; Reload(); }
    private bool EmptyLibrary() {
        return count == 0 && !starred && room.Length == 0 && Input("SearchBox").Text.Trim().Length == 0;
    }
    private async Task LoadPage(string preferred) {
        string q = Input("SearchBox").Text.Trim();
        bool track = trackQuery; trackQuery = false;
        if(q.Length>0 && searchMode!="keyword" && searchMode!="bm25")
            Label("SortLabel").Text = "检索中… 只为新增或变更的片段计算向量";
        var result = await db.Send(new { op="list", q=q, room=room, favorite=starred, track=track,
            mode=searchMode, offset=offset, limit=PageSize }, q.Length > 0 ? 600 : 90);
        evidence=result["evidence"] as Map ?? new Map();
        lastRevision = Str(result,"revision");
        total = Convert.ToInt32(result["total"]);
        if (offset > 0 && offset >= total) { offset = 0; await LoadPage(preferred); return; }
        count = Convert.ToInt32(result["count"]);
        initialized = true;
        Show("Loading", false);
        Label("AllCount").Text = count.ToString();
        Label("FavCount").Text = Str(result,"favorites");
        Label("CountLabel").Text = total.ToString();
        Label("PageTitle").Text = starred ? "我的收藏" : room.Length == 0 ? "全部记忆" : RoomName(room);
        Paint(Btn("AllButton"), !starred && room.Length == 0);
        Paint(Btn("FavoritesButton"), starred);
        Show("PrevButton", offset > 0); Show("NextButton", offset + PageSize < total);
        bool deepActive=object.Equals(result["deep_active"],true);
        Label("SortLabel").Text = (q.Length==0 || searchMode=="keyword" ? "最近更新" :
            searchMode=="deep" ? (deepActive ? "深度重排 · 前 "+Str(result,"pair_count")+" 条" : total==0?"无匹配结果":"未启用深度模型 · 混合排序") :
            searchMode=="hybrid" ? "混合检索 · 已重排" : searchMode=="bm25" ? "BM25 相关度" : "语义相似度") +
            (total > PageSize ? "   " + (offset+1) + "–" + Math.Min(offset+PageSize,total) : "");
        RenderCategories(((System.Collections.IEnumerable)result["rooms"]).Cast<Map>());
        var items = ((System.Collections.IEnumerable)result["items"]).Cast<Map>().ToList();
        rows.Clear();
        Element<StackPanel>("Notes").Children.Clear();
        foreach (var item in items) RenderRow(item);
        var active = items.FirstOrDefault(x => Str(x,"id") == preferred) ?? items.FirstOrDefault();
        Select(active);
        Element<ScrollViewer>("ListScroll").ScrollToTop();
        if (active != null && selected == preferred)
            rows.First(b => b.Tag == active).BringIntoView();
        RenderEmpty();
    }
    private void RenderEmpty() {
        Show("Columns", current != null || editing);
        Show("Welcome", current == null && !editing);
        if (current != null || editing) return;
        bool first = EmptyLibrary();
        Label("WelcomeTitle").Text = first ? "从第一条记忆开始" :
            (starred && Input("SearchBox").Text.Length == 0 ? "还没有收藏" : "没有匹配的记忆");
        Label("WelcomeText").Text = first ? "记下灵感、偏好或重要决定，随时在本机找回来。" :
            (starred && Input("SearchBox").Text.Length == 0 ? "点击记忆右上角的星标，就能在这里快速找到它。" : "换个关键词，或切换查找方式再试。");
        Btn("WelcomeAction").Content = first ? "写下第一条记忆" : "返回全部记忆";
        Show("WelcomeImport", first);
    }

    private void RenderCategories(IEnumerable<Map> groups) {
        var panel = Element<StackPanel>("Categories");
        panel.Children.Clear(); rooms.Clear();
        foreach (var g in groups) {
            string name = Str(g,"name");
            var block = new DockPanel();
            var dot = new System.Windows.Shapes.Ellipse {
                Width=8, Height=8, Margin=new Thickness(3,0,15,0), Fill=Color(palette[rooms.Count % palette.Length])
            };
            rooms.Add(name);
            block.Children.Add(dot);
            var num = new TextBlock { Text=Str(g,"count"), VerticalAlignment=VerticalAlignment.Center,
                FontSize=13, Margin=new Thickness(6,0,0,0) };
            DockPanel.SetDock(num,Dock.Right);
            block.Children.Add(num);
            block.Children.Add(new TextBlock {Text=RoomName(name), TextTrimming=TextTrimming.CharacterEllipsis, VerticalAlignment=VerticalAlignment.Center});
            var button = new Button { Style=(Style)View.Resources["Nav"], Content=block, ToolTip=name, Height=37 };
            Paint(button, room == name);
            button.Click += delegate { Browse(name, false); };
            panel.Children.Add(button);
        }
        if (rooms.Count == 0) panel.Children.Add(new TextBlock {
            Text="保存记忆后显示分类", Foreground=Color("#7D918E"), FontSize=12, Margin=new Thickness(12,6,0,0)
        });
    }
    private void RenderRow(Map item) {
        var block = new StackPanel();
        var meta = new DockPanel();
        var date = new TextBlock { Text=Stamp(item), FontSize=12, Foreground=Color("#718583"), VerticalAlignment=VerticalAlignment.Center };
        DockPanel.SetDock(date, Dock.Right);
        meta.Children.Add(date);
        if ((bool)item["favorite"]) meta.Children.Add(new TextBlock {Text="\uE735", FontFamily=new FontFamily("Segoe MDL2 Assets"),
            Foreground=Color("#D7911F"), FontSize=13, Margin=new Thickness(0,0,6,0), VerticalAlignment=VerticalAlignment.Center});
        string category = Str(item,"room");
        meta.Children.Add(new TextBlock {
            Text=RoomName(category), FontSize=12.5, Foreground=Color(palette[Math.Max(0,rooms.IndexOf(category))%palette.Length]),
            FontWeight=FontWeights.SemiBold, TextTrimming=TextTrimming.CharacterEllipsis, Margin=new Thickness(0,0,6,0)
        });
        block.Children.Add(meta);
        string text = Str(item,"content").Trim();
        string sample = Regex.Replace(text.Substring(0,Math.Min(text.Length,240)), @"\s+", " ");
        block.Children.Add(new TextBlock {
            Text=sample, FontSize=14.5, TextWrapping=TextWrapping.Wrap, MaxHeight=46, LineHeight=22,
            TextTrimming=TextTrimming.CharacterEllipsis, Margin=new Thickness(0,7,0,0), Foreground=Color("#203938")
        });
        if (Tags(item).Any()) block.Children.Add(new TextBlock {
            Text=String.Join("   ",Tags(item).Select(s => "#"+s)), TextTrimming=TextTrimming.CharacterEllipsis,
            Foreground=Color("#627E7A"), FontSize=12, Margin=new Thickness(0,8,0,0)
        });
        var button = new Button {
            Style=(Style)View.Resources["B"], HorizontalContentAlignment=HorizontalAlignment.Stretch,
            Content=block, Tag=item, Height=Double.NaN, Padding=new Thickness(14,12,14,13),
            Margin=new Thickness(0,0,0,8)
        };
        button.Click += delegate { Select(item); };
        rows.Add(button);
        Element<StackPanel>("Notes").Children.Add(button);
    }
    private void Select(Map item) {
        current = item; selected = Str(item,"id");
        foreach (var button in rows) {
            bool active = button.Tag == item;
            button.BorderBrush = Color(active ? "#67BEAD" : "#E3EBE9");
            button.Background = Color(active ? "#E8F6F2" : "#FFFFFF");
        }
        Show("Detail", item != null && !editing);
        if (item == null) return;
        Label("DetailContent").Text = Str(item,"content");
        Label("EvidenceLabel").Text = SourceLabel(Str(item,"source_type"))+" · "+TrustLabel(Str(item,"verification"))+
            (Str(item,"fact_scope")==""?"":" · "+Str(item,"fact_scope"));
        var signal=evidence.ContainsKey(selected) ? evidence[selected] as Map : null;
        Show("MatchInfo",signal!=null);
        if(signal!=null) {
            var sources = new List<string>();
            if(Str(signal,"review")=="conflict" || Str(signal,"review")=="disputed") sources.Add("存在冲突，需核实");
            string model=Str(signal,"model");
            if(signal["dense_rank"]!=null)
                sources.Add((model.StartsWith("bge-") ? "中文 BGE" : model=="hash" ? "哈希向量" : "MiniLM")+" 第 "+signal["dense_rank"]+" 名");
            if(signal["bm25_rank"]!=null) sources.Add("BM25 第 "+signal["bm25_rank"]+" 名");
            if(signal.ContainsKey("logit")) sources.Add("深度重排");
            if(signal.ContainsKey("passage")) sources.Add("长文片段匹配");
            if(signal.ContainsKey("features")) {
                var features=signal["features"] as Map;
                if(Convert.ToDouble(features["identifier_match"])>0) sources.Add("型号或数字匹配");
                if(Convert.ToDouble(features["identifier_conflict"])>0) sources.Add("型号或数字有差异");
                if(Convert.ToDouble(features["status_adjustment"])<0) sources.Add("历史记录降权");
                if(Convert.ToDouble(features["intent"])>0) {
                    if(Convert.ToDouble(features["decision"])>0) sources.Add("决策依据");
                    else if(Convert.ToDouble(features["cause"])>0) sources.Add("原因说明");
                    else if(Convert.ToDouble(features["temporal"])>0) sources.Add("时间匹配");
                }
                if(features.ContainsKey("answer_form") && Convert.ToDouble(features["answer_form"])<0)
                    sources.Add("缺少所问数值或型号");
                else if(Convert.ToDouble(features["intent"])<0) sources.Add("时间或条件可能不符");
            }
            if(Str(signal,"context_reason")=="weak_match") sources.Add("关联较弱，请核对原文");
            if(Str(signal,"context_reason")=="topic_only") sources.Add("仅主题相近，请核对原文");
            Label("MatchText").Text=String.Join("    ·    ",sources);
            var values=new List<string>();
            if(signal["cosine"]!=null) values.Add("余弦相似度  "+Convert.ToDouble(signal["cosine"]).ToString("0.000"));
            if(signal["bm25"]!=null) values.Add("BM25  "+Convert.ToDouble(signal["bm25"]).ToString("0.00"));
            if(signal.ContainsKey("logit")) values.Add("交叉编码  "+Convert.ToDouble(signal["logit"]).ToString("0.00"));
            if((bool)signal["reranked"])values.Add("重排分  "+Convert.ToDouble(signal["score"]).ToString("0.000"));
            Label("MatchScores").Text=String.Join("     ",values);
        }
        string status=Str(item,"status");
        Label("DetailRoom").Text = RoomName(Str(item,"room"))+
            (status=="superseded" ? " · 已被替代" : status=="stale" ? " · 待复核" : "");
        Label("DetailTime").Text = "更新于 " + Stamp(item,true);
        Label("DetailTime").ToolTip = "创建于 " + Str(item,"created");
        var tagList = Element<WrapPanel>("TagList");
        tagList.Children.Clear();
        foreach (var tag in Tags(item)) {
            tagList.Children.Add(new Border {
                Background=Color("#EFF4F3"), CornerRadius=new CornerRadius(6),
                Padding=new Thickness(9,4,9,4), Margin=new Thickness(0,0,6,6),
                Child=new TextBlock { Text="# "+tag, FontSize=13, Foreground=Color("#456961"), TextWrapping=TextWrapping.Wrap }
            });
        }
        var icon = Btn("StarButton");
        bool favorite = (bool)item["favorite"];
        icon.Content = favorite ? "\uE735" : "\uE734";
        icon.Foreground = Color(favorite ? "#DA951C" : "#506B68");
        icon.ToolTip = favorite ? "取消收藏" : "添加收藏";
        Element<ScrollViewer>("DetailScroll").ScrollToTop();
    }

    private string Draft() {
        return String.Join("\0", Input("EditorContent").Text, Input("EditorRoom").Text,
            Input("EditorTags").Text, Element<CheckBox>("EditorStar").IsChecked.ToString());
    }
    private bool Confirm(string prompt) {
        return MessageBox.Show(View,prompt,"MemPalace Evolve",MessageBoxButton.YesNo,
            MessageBoxImage.Question,MessageBoxResult.No) == MessageBoxResult.Yes;
    }
    private bool MayDiscard() {
        return Draft() == original || Confirm("这条记忆尚未保存。确定要放弃更改吗？");
    }
    private void Edit(Map item) {
        if (item!=null && Str(item,"status")=="superseded") {
            historyItem=item;
            OpenFeature("Insight");
            return;
        }
        searchTimer.Stop();
        editId = Str(item,"id");
        editVersion = Str(item,"edit_version");
        editing = true;
        if (current == null) {
            Show("ListPanel", false);
            Grid.SetColumn(Element<Grid>("ReadingPane"), 0);
            Grid.SetColumnSpan(Element<Grid>("ReadingPane"), 2);
        }
        Show("Welcome",false); Show("Columns",true); Show("Editor",true); Show("Detail",false);
        Label("EditorTitle").Text = item == null ? "新建记忆" : "编辑记忆";
        Input("EditorContent").Text = Str(item,"content");
        Input("EditorRoom").Text = item == null ? (room.Length == 0 ? "常规" : RoomName(room)) : RoomName(Str(item,"room"));
        Input("EditorTags").Text = item == null ? "" : String.Join("，", Tags(item));
        Element<CheckBox>("EditorStar").IsChecked = item == null ? starred : (bool)item["favorite"];
        original = Draft();
        Controls();
        Input("EditorContent").Focus();
    }
    private void EndEdit() {
        Show("ListPanel", true);
        Grid.SetColumn(Element<Grid>("ReadingPane"), 1);
        Grid.SetColumnSpan(Element<Grid>("ReadingPane"), 1);
        editing = false; Show("Editor", false); Show("Detail", current != null);
        RenderEmpty(); Controls();
    }
    private void Cancel() {
        if (!MayDiscard()) return;
        EndEdit(); Reload();
    }
    private void PickRoom() {
        var button = Btn("ChooseRoom");
        var menu = new ContextMenu { PlacementTarget=button, Placement=PlacementMode.Bottom, MaxHeight=320 };
        var names = rooms.Select(RoomName).Concat(new[] {"常规","工作","学习","生活","灵感"}).Distinct();
        foreach (var name in names) {
            string value = name;
            var choice = new MenuItem {Header=new TextBlock {Text=name,MaxWidth=235,TextTrimming=TextTrimming.CharacterEllipsis}};
            choice.Click += delegate { Input("EditorRoom").Text = value; };
            menu.Items.Add(choice);
        }
        menu.IsOpen = true;
    }
    private async void Save() {
        string text = Input("EditorContent").Text.Trim();
        if (text.Length == 0) { Toast("请先写下记忆内容。", true); Input("EditorContent").Focus(); return; }
        string category = Input("EditorRoom").Text.Trim();
        if (category == "") category = "常规";
        if (category == "常规" && !rooms.Contains(category)) category = "general";
        if (category == "交互记录" && rooms.Contains("playground") && !rooms.Contains(category)) category = "playground";
        if (editId.Length > 0 && RoomName(Str(current, "room")) == Input("EditorRoom").Text.Trim())
            category = Str(current, "room");
        var tags = Input("EditorTags").Text.Split(new[]{',','，','、'},StringSplitOptions.RemoveEmptyEntries)
            .Select(t=>t.Trim().TrimStart('#')).Where(t=>t.Length>0).Distinct().ToArray();
        bool star = Element<CheckBox>("EditorStar").IsChecked == true;
        await Execute("保存", async () => {
            var row = await db.Send(new { op="save", id=editId, content=text, room=category, tags=tags, favorite=star, expected_version=editVersion });
            EndEdit();
            ResetFilter(room == category ? room : "", starred && star);
            await LoadPage(Str((Map)row["item"],"id"));
            Toast("记忆已保存");
        });
    }
    private async void Favorite() {
        if (current == null) return;
        bool value = !(bool)current["favorite"];
        await Execute("更新收藏", async () => {
            await db.Send(new {op="favorite",id=selected,favorite=value});
            await LoadPage(selected);
            Toast(value ? "已加入我的收藏" : "已取消收藏");
        });
    }
    private async void Delete() {
        if (current == null || !Confirm("将这条记忆移入回收站？之后可以在回收站中恢复。")) return;
        await Execute("删除", async () => {
            await db.Send(new {op="delete", id=selected});
            await LoadPage("");
            Label("TrashCount").Text=Str(await db.Send(new {op="dashboard"}),"trash");
            Toast("已移入回收站");
        });
    }
    private void Copy(string text) {
        try {
            Clipboard.SetText(text);
            if (Visible("Overlay")) Feedback("MCP 配置已复制到剪贴板。"); else Toast("已复制全文");
        } catch (Exception) {
            if (Visible("Overlay")) Feedback("剪贴板正在使用，请重试。",true); else Toast("剪贴板正在使用，请重试。",true);
        }
    }
    private void Toast(string message, bool error=false) {
        Label("ToastText").Text = message;
        Element<Border>("Toast").Background = Color(error ? "#974337" : "#16483F");
        Show("Toast", true); toastTimer.Stop(); toastTimer.Start();
    }
    private void Feedback(string message, bool error=false) {
        Label("DialogFeedback").Text = message;
        Label("DialogFeedback").Foreground = Color(error ? "#A34037" : "#077564");
        Show("DialogFeedback", true);
    }
    private async void Dialog(bool backup) {
        searchTimer.Stop();
        Show("Toast",false); Show("DialogFeedback",false);
        Show("BackupPane",backup); Show("SettingsPane",!backup);
        Label("DialogTitle").Text = backup ? "备份与恢复" : "设置与帮助";
        Label("DataPath").Text = Launcher.DataDirectory;
        Label("DataPath").ToolTip = Launcher.DataDirectory;
        Label("WingLabel").Text = "当前分组  " + projectName;
        Show("Overlay", true); Controls(); Btn("CloseOverlay").Focus();
        if (!backup) {
            Label("ServiceLabel").Text = "正在检查服务…";
            await Execute("检查服务", async () => {
                var state = await db.Send(new {op="service_status"});
                Label("ServiceLabel").Text = "本地服务运行中    ·    进程 " + Str(state,"pid") + "    ·    连接 " + Str(state,"clients");
            });
        }
    }
    private void CloseDialog() { Show("Overlay",false); Controls(); RefreshCurrent(); }
    private async void Export() {
        var dialog = new SaveFileDialog {
            Title="导出当前分组的记忆", Filter="JSON 备份|*.json", AddExtension=true, DefaultExt=".json",
            FileName="MemPalace-" + DateTime.Now.ToString("yyyyMMdd-HHmm") + ".json", OverwritePrompt=true
        };
        if (dialog.ShowDialog(View) != true) return;
        await Execute("备份",async () => {
            var result = await db.Send(new {op="export", path=dialog.FileName});
            Feedback("已导出 " + Str(result,"count") + " 条记忆。");
        });
    }
    private async void Import() {
        var dialog = new OpenFileDialog {Title="打开 MemPalace 备份", Filter="JSON 备份|*.json", CheckFileExists=true};
        if (dialog.ShowDialog(View) != true) return;
        Feedback("正在导入，数据较多时请稍候。");
        await Execute("导入", async () => {
            var result = await db.Send(new {op="import",path=dialog.FileName}, 1800);
            Feedback("已导入 " + Str(result,"count") + " 条记忆，跳过 " + Str(result,"skipped") + " 条。");
            ResetFilter("",false);
        });
    }
}
