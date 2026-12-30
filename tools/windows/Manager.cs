using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Shapes;
using Microsoft.Win32;
using Map = System.Collections.Generic.Dictionary<string, object>;
using FilePath = System.IO.Path;

internal sealed partial class DesktopApp {
    private string page = "";
    private bool trackQuery;
    private string lastRevision = "";
    private Map historyItem;
    private string[] pendingFiles = new string[0];
    private string importRoom = "文档";
    private readonly Dictionary<string,string> headings = new Dictionary<string,string> {
        {"Projects","项目管理"},{"Handoff","项目交接"},{"Review","待确认"},{"Insight","版本与反馈"},
        {"Home","数据总览"},{"Documents","导入文档"},{"Graph","知识图谱"},
        {"Evolution","记忆进化"},{"Clients","AI 客户端"},{"Trash","回收站"},{"History","历史版本"}
    };
    private static List<Map> Items(Map data, string field) {
        return ((IEnumerable)data[field]).Cast<Map>().ToList();
    }
    private static string DateLabel(string date) {
        DateTime dt;
        return DateTime.TryParse(date, out dt) ? dt.ToLocalTime().ToString("yyyy/MM/dd  HH:mm") : date;
    }
    private static string Summary(string text, int max=90) {
        text = text.Replace("\r","").Replace("\n","  ").Trim();
        return text.Length>max ? text.Substring(0,max)+"…" : text;
    }
    private static TextBlock T(string text, double size=14, string color="#203A3D", bool bold=false) {
        return new TextBlock { Text=text, FontSize=size, Foreground=Color(color),
            FontWeight=bold ? FontWeights.SemiBold : FontWeights.Normal,
            TextWrapping=TextWrapping.Wrap, VerticalAlignment=VerticalAlignment.Center };
    }
    private static TextBlock Caption(string value, double top=5) {
        var t=T(value,13,"#607678");
        t.Margin=new Thickness(0,top,0,0); t.LineHeight=20;
        return t;
    }
    private static StackPanel Stack(params UIElement[] children) {
        var box=new StackPanel();
        foreach (var child in children) box.Children.Add(child);
        return box;
    }
    private static StackPanel Line(params UIElement[] children) {
        var p=Stack(children); p.Orientation=Orientation.Horizontal; p.VerticalAlignment=VerticalAlignment.Center;
        return p;
    }
    private static DockPanel Pair(UIElement left, UIElement right) {
        var p=new DockPanel();
        DockPanel.SetDock(right,Dock.Right); p.Children.Add(right); p.Children.Add(left);
        return p;
    }
    private static Border Card(UIElement child, double padding=18, string background="White") {
        return new Border { Background=Color(background), CornerRadius=new CornerRadius(13),
            BorderThickness=new Thickness(1), BorderBrush=Color("#DFE8E8"),
            Child=child, Padding=new Thickness(padding), Margin=new Thickness(0,0,0,14) };
    }
    private Button ActionButton(string label, Action action, string kind="Outlined", string id=null) {
        var b=new Button { Content=label, Style=(Style)View.Resources[kind], Height=34,
            Margin=new Thickness(7,0,0,0), Padding=new Thickness(13,0,13,0), FontSize=13 };
        if (id!=null) { b.Name=id; System.Windows.Automation.AutomationProperties.SetAutomationId(b,id); }
        b.Click+=delegate { if(!busy) action(); };
        return b;
    }
    private static TextBlock Symbol(string glyph, double size=19, string color="#087D70") {
        var t=T(glyph,size,color); t.FontFamily=new FontFamily("Segoe MDL2 Assets");
        t.HorizontalAlignment=HorizontalAlignment.Center;
        return t;
    }
    private static Border Mark(string glyph, string bg="#E2F5EE", string fg="#087768", int size=36) {
        return new Border { Background=Color(bg), CornerRadius=new CornerRadius(10),
            Height=size,Width=size,Child=Symbol(glyph,size*0.48,fg), VerticalAlignment=VerticalAlignment.Center };
    }
    private static Grid Split(UIElement left, UIElement right, int lhs=55) {
        var grid=new Grid();
        grid.ColumnDefinitions.Add(new ColumnDefinition {Width=new GridLength(lhs,GridUnitType.Star)});
        grid.ColumnDefinitions.Add(new ColumnDefinition {Width=new GridLength(14)});
        grid.ColumnDefinitions.Add(new ColumnDefinition {Width=new GridLength(100-lhs,GridUnitType.Star)});
        Grid.SetColumn(right,2);
        grid.Children.Add(left); grid.Children.Add(right);
        return grid;
    }
    private Border Field(TextBox box, int height=38) {
        return new Border {Style=(Style)View.Resources["Box"],Height=height,Padding=new Thickness(10,0,10,0),Child=box};
    }
    private static ScrollViewer Scroll(UIElement content) {
        return new ScrollViewer {Content=content,VerticalScrollBarVisibility=ScrollBarVisibility.Auto,
            HorizontalScrollBarVisibility=ScrollBarVisibility.Disabled};
    }
    private void Present(FrameworkElement content, bool scroll=true) {
        var holder=Element<ContentControl>("FeatureHost");
        holder.Content = new Border { Padding=new Thickness(26,3,25,12),Child=content };
        if (scroll) {
            var frame=(UIElement)holder.Content;
            holder.Content=null;
            holder.Content=Scroll(frame);
        }
    }
    private void BindManager() {
        // Watch for MCP / REST writes without polling Chroma or losing an edit.
        var watch=new System.Windows.Threading.DispatcherTimer { Interval=TimeSpan.FromSeconds(6) };
        watch.Tick+=async delegate {
            if(!initialized || closed || busy || editing || !View.IsActive || Visible("Overlay")
                || (page!="" && page!="Home") || Input("SearchBox").IsKeyboardFocused) return;
            watch.Stop();
            try {
                var state=await db.Send(new {op="service_status"},10);
                if(!closed && !busy && !editing && !Visible("Overlay") && Str(state,"revision")!=lastRevision) {
                    if(page=="Home") OpenFeature("Home");
                    else if(page=="") await Execute("刷新",()=>LoadPage(selected));
                }
            } catch(Exception) {
                if(!closed) Toast("本地服务暂时不可用，请刷新重试。",true);
            } finally { if(!closed)watch.Start(); }
        };
        View.Closed+=delegate {watch.Stop();};
        watch.Start();
        foreach (string key in headings.Keys.Where(k=>k!="History" && k!="Insight")) {
            string target=key;
            Btn(key+"Button").Click+=delegate { OpenFeature(target); };
        }
        Btn("HeaderImport").Click+=delegate { OpenFeature("Documents"); };
        Btn("InsightButton").Click+=delegate { if(current!=null) { historyItem=current; OpenFeature("Insight"); } };
        Btn("HistoryButton").Click+=delegate {
            if(current==null) return;
            historyItem=current; OpenFeature("History");
        };
        Btn("FullBackupButton").Click+=delegate { FullBackup(false); };
        Btn("RestoreFullButton").Click+=delegate { FullBackup(true); };
        View.AllowDrop=true;
        View.PreviewDragOver+=(s,e)=>{
            e.Effects=CanDrop(e) ? DragDropEffects.Copy : DragDropEffects.None;
            e.Handled=true;
        };
        View.PreviewDrop+=(s,e)=>{
            if(CanDrop(e)) ChooseFiles((string[])e.Data.GetData(DataFormats.FileDrop));
            e.Handled=true;
        };
    }
    private bool CanDrop(DragEventArgs e) {
        return initialized && !editing && !busy && !Visible("Overlay") && e.Data.GetDataPresent(DataFormats.FileDrop);
    }
    private void SwitchPage(string name) {
        page=name;
        searchTimer.Stop();
        bool library=name.Length==0;
        Show("LibraryView",library); Show("FeatureHost",!library);
        Show("CountPill",library); Show("SearchPanel",library); Show("CategorySection",library);
        Show("HeaderImport",name!="Documents");
        Label("PageTitle").Text=library ? "全部记忆" : headings[name];
        if(library) Element<ContentControl>("FeatureHost").Content=null;
        Paint(Btn("AllButton"),library && !starred && room=="");
        Paint(Btn("FavoritesButton"),library && starred);
        foreach(string key in headings.Keys.Where(k=>k!="History" && k!="Insight")) Paint(Btn(key+"Button"),name==key);
    }
    private void RefreshCurrent() {
        if(page=="") Reload(); else OpenFeature(page);
    }
    private void NewNote() {
        if(!LeaveHandoff()) return;
        if(page!="") {
            ResetFilter("",false); SwitchPage("");
            current=null; selected=""; rows.Clear(); Element<StackPanel>("Notes").Children.Clear();
            Label("CountLabel").Text=count.ToString();
        }
        Edit(null);
    }
    private async void Locate(string id) {
        await Execute("打开记忆",async ()=>{
            var hit=await db.Send(new {op="locate",id=id});
            ResetFilter("",false); offset=Convert.ToInt32(hit["index"])/PageSize*PageSize;
            SwitchPage(""); await LoadPage(id);
        });
    }
    private async void OpenFeature(string name) {
        if(busy || editing || !LeaveHandoff()) return;
        SwitchPage(name);
        Present(Caption("正在读取本机数据…"));
        await Execute("加载"+headings[name],async ()=>{ await DrawPage(name); });
    }
    private async Task DrawPage(string name) {
        if(name=="Projects") ProjectList(await db.Send(new {op="projects"}));
        if(name=="Handoff") Handoff(await db.Send(new {op="resume"}));
        if(name=="Review") ReviewPage(await db.Send(new {op="review_queue"}));
        if(name=="Insight") Insight(await db.Send(new {op="version_chain",id=Str(historyItem,"id")},180));
        if(name=="Home") Dashboard(await db.Send(new {op="dashboard"}));
        if(name=="Trash") ArchivePage(await db.Send(new {op="list_trash"}),false);
        if(name=="History") ArchivePage(await db.Send(new {op="history",id=Str(historyItem,"id")}),true);
        if(name=="Evolution") Evolution(await db.Send(new {op="evolution"}));
        if(name=="Graph") await GraphData();
        if(name=="Documents") Documents(null);
        if(name=="Clients") Clients(await db.Send(new {op="client_list"}));
    }
    private async void RunChange(string title,object request,string confirm=null) {
        if(confirm!=null && !Confirm(confirm)) return;
        await Execute(title,async ()=>{
            var result=await db.Send(request,300);
            string message=Str(result,"message");
            if(page=="History") {
                string key=Str(historyItem,"id");
                ResetFilter("",false); SwitchPage(""); await LoadPage(key);
            } else {
                await DrawPage(page);
            }
            if(page!="Home") UpdateCounters(await db.Send(new {op="dashboard"}));
            Toast(message=="" ? title+"完成" : message);
        });
    }

    private void UpdateCounters(Map d) {
        ProjectLabel(d);
        count=Convert.ToInt32(d["count"]);
        Label("AllCount").Text=count.ToString();
        Label("CountLabel").Text=count.ToString();
        Label("FavCount").Text=Str(d,"favorites");
        Label("TrashCount").Text=Str(d,"trash");
        RenderCategories(Items(d,"rooms"));
    }

    private Border Metric(string title,string value,string glyph,string bg,string fg,int index) {
        var number=T(value,27,"#13383C",true);
        number.Margin=new Thickness(0,1,0,0);
        var label=T(title,13,"#547073");
        var card=Card(Stack(Pair(label,Mark(glyph,bg,fg,31)),number),15);
        card.Margin=new Thickness(index==0 ? 0:7,0,index==3 ? 0:7,14);
        return card;
    }
    private void Dashboard(Map d) {
        UpdateCounters(d);
        lastRevision=Str(d,"revision");
        initialized=true; Show("Loading",false);
        var stats=new UniformGrid{Columns=4};
        stats.Children.Add(Metric("全部记忆",Str(d,"count"),"\uE8F1","#DDF4EB","#097F70",0));
        stats.Children.Add(Metric("近 7 天新增",Str(d,"week_count"),"\uE9D2","#E6EDFF","#4D6DCA",1));
        stats.Children.Add(Metric("我的收藏",Str(d,"favorites"),"\uE735","#FFF1D9","#CA8324",2));
        stats.Children.Add(Metric("记忆分类",Str(d,"room_count"),"\uE8EC","#EFE8FF","#8061BE",3));
        var recent=Stack(Pair(T("最近更新",17,"#18393C",true),ActionButton("查看全部  ›",()=>Browse("",false),"B")));
        var valid=Items(d,"recent");
        foreach(var it in valid.Take(4)) {
            Map note=it;
            var title=T(Summary(Str(note,"content"),65));
            title.TextWrapping=TextWrapping.NoWrap; title.TextTrimming=TextTrimming.CharacterEllipsis;
            var row=ActionButton("",()=>Locate(Str(note,"id")),"B");
            row.HorizontalContentAlignment=HorizontalAlignment.Stretch;
            row.Height=48; row.Padding=new Thickness(2,0,3,0); row.Margin=new Thickness(0,2,0,0);
            var doc=Mark("\uE70B","#E8F5F0","#128675",31); doc.Margin=new Thickness(0,0,10,0);
            var line=new DockPanel();
            line.Children.Add(doc);
            var stamp=T(Stamp(note),12,"#6A8184"); DockPanel.SetDock(stamp,Dock.Right);
            stamp.Margin=new Thickness(10,0,0,0); line.Children.Add(stamp);
            var sub=T(RoomName(Str(note,"room")),12,"#657C7E"); sub.Margin=new Thickness(0,3,0,0);
            sub.TextTrimming=TextTrimming.CharacterEllipsis; sub.TextWrapping=TextWrapping.NoWrap;
            line.Children.Add(Stack(title,sub)); row.Content=line;
            recent.Children.Add(row);
        }
        if(valid.Count==0) {
            var start=ActionButton("写下第一条记忆",NewNote,"Primary"); start.HorizontalAlignment=HorizontalAlignment.Left;
            start.Margin=new Thickness(0,14,0,0);
            recent.Children.Add(Caption("还没有记忆。可以先写下一条灵感，或拖入文档开始整理。",18));
            recent.Children.Add(start);
        }
        var activity=Stack(T("最近活动",17,"#18393C",true));
        foreach(var entry in Items(d,"activity").Take(6)) {
            var time=T(DateLabel(Str(entry,"time")).Replace(DateTime.Now.ToString("yyyy/"),""),12,"#728788");
            var label=T("●    "+Str(entry,"action"),13,"#267B71");
            label.ToolTip=Str(entry,"content");
            var line=Pair(label,time); line.Margin=new Thickness(0,15,0,0);
            activity.Children.Add(line);
        }
        if (activity.Children.Count==1) activity.Children.Add(Caption("新建、整理和搜索记忆后，这里会显示操作记录。",14));
        var storage=Caption("本地数据占用  "+Str(d,"storage_mb")+" MB     ·     当前分组  "+Str(d,"wing")+"     ·     历史版本  "+Str(d,"versions"),2);
        storage.Margin=new Thickness(1,1,0,7);
        var board=Stack(stats, Split(Trend(Items(d,"trend")),Donut(Items(d,"rooms")),57),
            Split(Card(recent),Card(activity),57),storage);
        Present(board);
    }

    private Border Trend(List<Map> days) {
        var graph=new Canvas{Height=175,ClipToBounds=true};
        var key=Line(T("● 新增   ",12,"#108977"),T("● 操作",12,"#6676CD"));
        graph.SizeChanged+=delegate {
            graph.Children.Clear();
            double width=graph.ActualWidth;
            if (width<100 || days.Count<2) return;
            double max=Math.Max(4,days.Max(d=>Math.Max(Convert.ToDouble(d["count"]),Convert.ToDouble(d["events"]))));
            max=Math.Ceiling(max/4)*4;
            for(int i=0;i<=4;i++){
                double y=16+i*32;
                graph.Children.Add(new System.Windows.Shapes.Line { X1=30,X2=width-15,Y1=y,Y2=y,
                    Stroke=Color("#DEE9E7"),StrokeDashArray=new DoubleCollection{3,4} });
                Place(graph,T((max*(4-i)/4).ToString(),11,"#849594"),0,y-8);
            }
            foreach(string field in new[] {"events","count"}) {
                bool added=field=="count";
                Brush brush=Color(added ? "#11927E" : "#7886D9");
                var points=new PointCollection();
                for(int i=0;i<days.Count;i++){
                    double x=34+(width-54)*i/(days.Count-1);
                    double y=144-128*Convert.ToDouble(days[i][field])/max;
                    points.Add(new Point(x,y));
                    if(added) Place(graph,T(Str(days[i],"label"),11,"#687F81"),x-15,153);
                }
                if(added) {
                    var area=points.Clone();
                    area.Add(new Point(points.Last().X,144));area.Add(new Point(points.First().X,144));
                    graph.Children.Add(new Polygon{Points=area,Fill=new LinearGradientBrush(
                        System.Windows.Media.Color.FromArgb(64,28,182,146),
                        System.Windows.Media.Color.FromArgb(2,28,182,146),90)});
                }
                graph.Children.Add(new Polyline{Points=points,Stroke=brush,StrokeThickness=2.3,StrokeLineJoin=PenLineJoin.Round});
                for(int i=0;i<points.Count;i++) {
                    var dot=new Ellipse{ Width=9, Height=9, Fill=Brushes.White,Stroke=brush,StrokeThickness=2,
                        ToolTip=Str(days[i],"label")+"    新增 "+Str(days[i],"count")+" 条    操作 "+Str(days[i],"events")+" 次" };
                    Place(graph,dot,points[i].X-4.5,points[i].Y-4.5);
                }
            }
        };
        graph.Margin=new Thickness(0,12,0,0);
        return Card(Stack(Pair(T("近 7 天趋势",17,"#16383C",true),key),graph));
    }
    private static void Place(Canvas canvas,UIElement node,double x,double y) {
        Canvas.SetLeft(node,x); Canvas.SetTop(node,y); canvas.Children.Add(node);
    }
    private Border Donut(List<Map> groups) {
        var chart=new Canvas{Width=142,Height=142};
        Place(chart,new Ellipse{Width=122,Height=122,Stroke=Color("#EBF1F0"),StrokeThickness=17},10,10);
        var legend=new StackPanel { VerticalAlignment=VerticalAlignment.Center };
        double start=-90;
        for(int i=0;i<Math.Min(groups.Count,5);i++){
            bool rest=i==4 && groups.Count>5;
            string label=Str(groups[i],"name");
            int n=rest ? groups.Skip(i).Sum(x=>Convert.ToInt32(x["count"])):Convert.ToInt32(groups[i]["count"]);
            var color=Color(palette[i]);
            double delta=360.0*n/Math.Max(count,1);
            PointCollection pts=new PointCollection();
            double gap=Math.Min(3,delta/6);
            for(double a=start;a<=start+delta-gap;a+=Math.Min(2,delta/3)) {
                double angle=Math.PI*a/180;
                pts.Add(new Point(71+52.5*Math.Cos(angle),71+52.5*Math.Sin(angle)));
            }
            chart.Children.Add(new Polyline{Points=pts,Stroke=color,StrokeThickness=17});
            start+=delta;
            var mark=new Ellipse{Width=9,Height=9,Fill=color,Margin=new Thickness(0,0,8,0)};
            var text=T(rest?"其他":RoomName(label),13);
            text.TextTrimming=TextTrimming.CharacterEllipsis; text.TextWrapping=TextWrapping.NoWrap;
            var dock=new DockPanel();dock.Children.Add(mark);dock.Children.Add(text);
            var button=ActionButton("",()=>Browse(rest?"":label,false),"B");
            button.Height=30;button.ToolTip=rest?"查看全部":label;
            button.Margin=new Thickness(3,0,0,0); button.Padding=new Thickness(3,0,0,0);
            button.HorizontalContentAlignment=HorizontalAlignment.Stretch;
            button.Content=Pair(dock,T(n.ToString(),13,"#354E51",true));
            legend.Children.Add(button);
        }
        if(groups.Count==0) legend.Children.Add(Caption("保存记忆后会显示分类占比。"));
        var num=T(count.ToString(),24,"#173A3B",true); num.TextAlignment=TextAlignment.Center;
        var caption=T("条记忆",12,"#617B80"); caption.TextAlignment=TextAlignment.Center;
        var block=Stack(num,caption); block.Width=98; Place(chart,block,22,46);
        var holder=new Viewbox{ Child=chart, Stretch=Stretch.Uniform, MaxWidth=160 };
        var seg=Split(holder,legend,47); seg.Height=173;seg.Margin=new Thickness(0,12,0,0);
        return Card(Stack(T("分类分布",17,"#16383C",true),seg));
    }

    private void ArchivePage(Map data,bool history) {
        var panel=new StackPanel();
        var header=T(history ? "每次编辑会保留修改前的版本。恢复时也会保存当前内容。"
            : "恢复会把记录放回记忆库，已到期的记录将取消过期时间。彻底删除无法撤销。",13,"#516F72");
        var intro=Pair(header,history ? (UIElement)ActionButton("返回记忆",()=>Locate(Str(historyItem,"id"))) :
            T("  "+Str(data,"count")+" 条",14,"#0B7767",true));
        panel.Children.Add(Card(intro,16,"#EAF6F2"));
        var entries=Items(data,"items");
        if (!history) Label("TrashCount").Text=entries.Count.ToString();
        if(entries.Count==0) panel.Children.Add(Blank(history?"还没有历史版本":"回收站是空的",
            history?"编辑并保存记忆后可在这里查看旧版本。":"从桌面移除的记忆会保存在这里。",history?"\uE81C":"\uE74D"));
        foreach(var item in entries) {
            var key=Str(item,"id");
            var controls=Line();
            string time=DateLabel(Str(item,history?"saved_at":"deleted_at"));
            if(history) {
                var version=Convert.ToInt32(item["version"]);
                controls.Children.Add(ActionButton("恢复此版本",()=>RunChange("恢复版本",
                    new {op="revert",id=Str(historyItem,"id"),version=version},"将这条记忆恢复到 "+time+" 的版本？当前内容也会保留。")));
            } else {
                controls.Children.Add(ActionButton("恢复",()=>RunChange("恢复记忆",new {op="restore",id=key})));
                var purge=ActionButton("彻底删除",()=>RunChange("彻底删除",new {op="purge_trash",id=key},
                    "将彻底删除这条记忆及随附的历史版本，无法撤销。确定继续吗？"),"B");
                purge.Foreground=Color("#B74739");
                controls.Children.Add(purge);
            }
            var subtitle=T(time+"   ·   "+RoomName(Str(item,"room"))+"   ·   "+Str(item,"reason"),13,"#64797C");
            var body=T(Str(item,"content"),15);body.LineHeight=24;body.Margin=new Thickness(0,8,0,0);
            panel.Children.Add(Card(Stack(Pair(subtitle,controls),new ScrollViewer{
                MaxHeight=181,VerticalScrollBarVisibility=ScrollBarVisibility.Auto, Content=body})));
        }
        Present(panel);
    }
    private Border Blank(string title,string body,string icon) {
        var a=T(title,18,"#254447",true); a.HorizontalAlignment=HorizontalAlignment.Center;
        a.Margin=new Thickness(0,13,0,2);
        var b=Caption(body); b.HorizontalAlignment=HorizontalAlignment.Center;
        return Card(Stack(Mark(icon,"#E0F4EE","#087769",48),a,b),36);
    }
    private void Evolution(Map data) {
        bool auto=(bool)data["auto"];
        var token=Str(data,"token");
        var items=Items(data,"items");
        var toggle=ActionButton(auto ? "关闭自动评分" : "开启自动评分",()=>RunChange("自动评分",
            new {op="evolve",auto=!auto},auto?null:"允许在访问记忆列表时每小时最多自动调整一次评分？不会自动移除记忆。"),auto?"Outlined":"Primary","AutoScore");
        var panel=Stack(Card(Pair(Stack(T("自动评分    "+(auto?"已开启":"已关闭"),17,"#116955",true),
            Caption("访问记忆列表时每小时最多运行一次。过期和重复记录需你确认后才会移入回收站。")),toggle),20,"#E6F5EF"));
        var checkboxes=new List<CheckBox>();
        var apply=ActionButton("应用选中建议",delegate {
            var ids=checkboxes.Where(c=>c.IsChecked==true).Select(c=>(string)c.Tag).ToList();
            if(ids.Count==0) { Toast("请先勾选需要处理的建议。"); return; }
            RunChange("处理建议",new {op="evolve",token=token,ids=ids},
                "按预览处理选中的 "+ids.Count+" 项建议？移除的记忆将进入回收站。");
        },"Primary","ApplySuggestions");
        var all=ActionButton("全选",delegate{
            bool check=checkboxes.Any(x=>x.IsChecked!=true);
            foreach(var c in checkboxes)c.IsChecked=check;
        },"B");
        var controls=Line(all,apply);
        var heading=Pair(T("整理建议   "+items.Count,17,"#203A3D",true),controls);
        heading.Margin=new Thickness(0,3,0,12);
        panel.Children.Add(heading);
        apply.IsEnabled=all.IsEnabled=items.Count>0;
        if(items.Count==0) panel.Children.Add(Blank("暂时没有待处理的建议","已检查重复、过期、冲突和重要性变化。","\uE73E"));
        foreach(var it in items) {
            var c=new CheckBox{Tag=Str(it,"id"),VerticalContentAlignment=VerticalAlignment.Center,
                Content=T(Str(it,"title")+"   ·   "+RoomName(Str(it,"room")),14,"#17685B",true)};
            checkboxes.Add(c);
            var action=T(Str(it,"action"),13,"#7F542A",true);
            var body=T(Summary(Str(it,"content"),210)); body.Margin=new Thickness(0,10,0,2);
            panel.Children.Add(Card(Stack(Pair(c,action),body,Caption(Str(it,"reason"))),16));
        }
        var runs=Items(data,"logs");
        var title=T("进化记录",17,"#203A3D",true); title.Margin=new Thickness(0,9,0,13);
        panel.Children.Add(title);
        if(runs.Count==0) panel.Children.Add(Card(Caption("尚未执行进化。处理记录会保存在本机，未被后续修改的操作可以撤销。",0)));
        foreach(var log in runs) {
            string id=Str(log,"id");
            UIElement undo=(bool)log["can_undo"] ? (UIElement)ActionButton("撤销本次",()=>RunChange("撤销",
                new {op="undo_evolve",id=id},"撤销本次进化涉及的评分与归档操作？")) :
                Caption((bool)log["undone"]?"已撤销":"记录已变更",0);
            panel.Children.Add(Card(Pair(Stack(T(Str(log,"message")),Caption(DateLabel(Str(log,"time")))),undo),15));
        }
        Present(panel);
    }

    private void ChooseFiles(string[] paths) {
        if(paths.Length==0 || paths.Length>50 || paths.Any(f=>!File.Exists(f))) {
            Toast("一次可选择 1 至 50 个文件，不支持文件夹。",true); return;
        }
        pendingFiles=paths.Distinct(StringComparer.OrdinalIgnoreCase).ToArray();
        OpenFeature("Documents");
    }
    private void Documents(Map result) {
        var panel=new StackPanel();
        var pick=ActionButton("选择文件",delegate {
            var picker=new OpenFileDialog{ Multiselect=true,Title="选择导入的文档",
                Filter="支持的文档|*.txt;*.md;*.markdown;*.pdf;*.docx;*.doc|所有文件|*.*" };
            if(picker.ShowDialog(View)==true) ChooseFiles(picker.FileNames);
        },"Primary","PickDocuments");
        pick.HorizontalAlignment=HorizontalAlignment.Center;pick.Margin=new Thickness(0,15,0,0);
        var title=T("将文档拖到窗口，或从本机选择",19,"#1D4D47",true);
        title.HorizontalAlignment=HorizontalAlignment.Center;title.Margin=new Thickness(0,12,0,0);
        var note=Caption("TXT、Markdown、PDF、Word   ·   单次最多 50 个文件");
        note.HorizontalAlignment=HorizontalAlignment.Center;
        panel.Children.Add(Card(Stack(Mark("\uE898","#C6ECE0","#0D7867",48),title,note,pick),26,"#EBF8F3"));
        var roomBox=new TextBox{Text=importRoom,MaxLength=100,Name="ImportCategory"};
        roomBox.TextChanged+=delegate {importRoom=roomBox.Text;};
        var input=Field(roomBox); input.Width=166;input.Margin=new Thickness(12,0,0,0);
        var submit=ActionButton("开始导入  ("+pendingFiles.Length+")",async delegate {
            if(String.IsNullOrWhiteSpace(importRoom)) { Toast("请填写目标分类。",true);return; }
            await Execute("文档导入",async ()=>{
                var progress=Card(T("正在本机提取并索引文本，请稍候…",14,"#077564"),12,"#E5F5ED");
                panel.Children.Insert(0,progress);
                Map answer;
                try {answer=await db.Send(new {op="import_documents",paths=pendingFiles,room=importRoom.Trim()},1800);}
                finally {panel.Children.Remove(progress);}
                pendingFiles=new string[0];
                Documents(answer);
                UpdateCounters(await db.Send(new {op="dashboard"}));
            });
        },"Primary","StartImport");
        submit.IsEnabled=pendingFiles.Length>0;
        var clear=ActionButton("清空选择",()=>{pendingFiles=new string[0];Documents(null);},"B");
        panel.Children.Add(Card(Stack(Pair(Line(T("目标分类"),input),Line(clear,submit)),Caption(
            "保留来源并分段存入记忆。重复片段将跳过。扫描版 PDF 需先识别文字，原始文件不会被改动。",12))));
        if(result!=null) {
            panel.Children.Add(Card(Pair(T(Str(result,"message"),14,"#146F60",true),
                ActionButton("查看记忆",()=>Browse(importRoom.Trim(),false))),16,"#E9F6F1"));
            foreach(var file in Items(result,"files")){
                var error=Str(file,"error");
                panel.Children.Add(Card(Stack(T(Str(file,"name")),error!="" ? T(error,13,"#B44C43"):
                    Caption("新增 "+Str(file,"count")+" 条    ·    跳过 "+Str(file,"skipped")+" 条")),13));
            }
        }
        foreach(string f in pendingFiles) {
            var label=T(FilePath.GetFileName(f));label.ToolTip=f;
            panel.Children.Add(Card(Pair(label,ActionButton("移除",()=>{
                pendingFiles=pendingFiles.Where(x=>x!=f).ToArray();Documents(null);
            },"B")),10));
        }
        Present(panel);
    }
    private void Clients(Map data) {
        var panel=Stack(Card(Stack(T("连接到本机记忆服务",17,"#17685B",true),
            Caption("先查看配置再接入。仅授予受信任的客户端访问权限。测试只验证本机 MCP 启动与工具发现，不代表第三方已启用。")),
            18,"#E6F5EF"));
        foreach(var client in Items(data,"clients")) {
            string key=Str(client,"id");
            bool configured=(bool)client["configured"];
            var report=Caption("");report.Visibility=Visibility.Collapsed;
            var snippet=new TextBox {Text=Str(client,"preview"), IsReadOnly=true,TextWrapping=TextWrapping.Wrap,
                FontFamily=new FontFamily("Consolas, Microsoft YaHei UI"),FontSize=13,Padding=new Thickness(10),Background=Color("#F5F8F9"),
                MaxHeight=176,VerticalScrollBarVisibility=ScrollBarVisibility.Auto};
            var details=new Expander { Header="配置预览",Content=snippet,Margin=new Thickness(0,12,0,0) };
            var path=Caption(Str(client,"path")); path.ToolTip=Str(client,"path");
            var test=ActionButton("测试连接",async delegate{
                report.Visibility=Visibility.Visible;
                report.Text="正在验证本机 MCP 服务…";
                await Execute("测试连接",async ()=>{
                    try {report.Text=Str(await db.Send(new {op="client_test",client=key}),"message");}
                    catch(Exception e){report.Text=e.Message;}
                });
            });
            var change=ActionButton(configured?"断开":"一键接入",async delegate{
                string prompt=(configured?"只移除 MemPalace 配置，保留客户端的其他设置？":"将允许此客户端读取、写入和删除本机记忆，确定写入配置吗？")
                    +"\n\n"+Str(client,"name")+"\n"+Str(client,"path")+"\n\n已有配置会先备份。";
                if(!Confirm(prompt))return;
                await Execute("更新客户端配置",async ()=>{
                    var answer=await db.Send(new {op=configured?"client_disconnect":"client_connect",client=key,confirmed=true});
                    Clients(await db.Send(new {op="client_list"}));
                    MessageBox.Show(View,Str(answer,"message"),"MemPalace Evolve",MessageBoxButton.OK,MessageBoxImage.Information);
                });
            },configured?"Outlined":"Primary");
            var actions=Line(ActionButton("复制",()=>Copy(snippet.Text),"B"),test,change);
            var header=Stack(T(Str(client,"name"),17,"#17383C",true),
                T(Str(client,"status"),13,configured ? "#05786C":"#617B80"));
            panel.Children.Add(Card(Stack(Pair(header,actions),path,details,report)));
        }
        Present(panel);
    }
    private async void FullBackup(bool restore) {
        FileDialog picker=restore ? (FileDialog)new OpenFileDialog{Title="选择可信的完整备份",CheckFileExists=true} :
            new SaveFileDialog{Title="创建完整备份",OverwritePrompt=true,FileName="MemPalace-full-"+DateTime.Now.ToString("yyyyMMdd-HHmm")+".zip"};
        picker.Filter="MemPalace 完整备份|*.zip";picker.DefaultExt=".zip";
        if(picker.ShowDialog(View)!=true) return;
        if(restore && !Confirm("请只恢复可信的本程序备份。当前数据目录的所有分组、图谱、历史和回收站将被替换。恢复前会自动保存一份备份。确定继续吗？\n\n"+picker.FileName)) return;
        Feedback(restore?"正在验证完整性并恢复…":"正在保存数据与索引…");
        await Execute(restore?"恢复":"备份",async ()=>{
            var answer=await db.Send(new {op=restore?"restore_full":"backup_full",path=picker.FileName},1800);
            Feedback(Str(answer,"message"));
            if(restore) {ResetFilter("",false); SwitchPage("Home"); initialized=true; }
        });
    }
}
