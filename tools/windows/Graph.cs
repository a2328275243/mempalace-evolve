using System;
using System.Collections;
using System.Collections.Generic;
using System.Linq;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Shapes;
using Map = System.Collections.Generic.Dictionary<string, object>;

internal sealed partial class DesktopApp {
    private string graphFocus="", graphQuery="";
    private int graphPage;
    private bool includeTags=true;
    private Map graph;
    private StackPanel inspector;
    private readonly Dictionary<string,Point> locations=new Dictionary<string,Point>();
    private Canvas space;
    private Grid viewport;
    private ScaleTransform scale;
    private TranslateTransform translate;

    private async Task GraphData() {
        graph=await db.Send(new {op="graph",focus=graphFocus,q=graphQuery,page=graphPage,tags=includeTags});
        graphFocus=Str(graph,"focus");
        graphPage=Convert.ToInt32(graph["page"]);
        var body=new DockPanel();
        var query=new ComboBox{IsEditable=true,Text=graphQuery,Height=35,VerticalContentAlignment=VerticalAlignment.Center,
            ToolTip="按节点或关系搜索，或展开选择已有节点",IsTextSearchEnabled=false,MaxDropDownHeight=275};
        foreach(string name in ((IEnumerable)graph["matches"]).Cast<string>())query.Items.Add(name);
        query.SelectionChanged+=delegate {
            if(query.SelectedItem==null)return;
            FocusOn(Convert.ToString(query.SelectedItem));
        };
        Action search=delegate {graphQuery=query.Text.Trim();graphFocus="";graphPage=0;OpenFeature("Graph");};
        query.KeyDown+=(s,e)=>{if(e.Key==Key.Enter){e.Handled=true;search();}};
        var tags=new CheckBox{Content="显示标签关联",IsChecked=includeTags,VerticalAlignment=VerticalAlignment.Center,
            VerticalContentAlignment=VerticalAlignment.Center,Margin=new Thickness(12,0,6,0)};
        tags.Click+=delegate {includeTags=tags.IsChecked==true;graphPage=0;OpenFeature("Graph");};
        var searchBox=new Grid();
        searchBox.Children.Add(query);
        var hintText=T("搜索实体或关系，或展开选择节点",13,"#758B8D");
        hintText.IsHitTestVisible=false; hintText.Margin=new Thickness(8,0,27,0);
        hintText.TextWrapping=TextWrapping.NoWrap;hintText.TextTrimming=TextTrimming.CharacterEllipsis;
        Action updateHint=()=>{ hintText.Visibility=String.IsNullOrEmpty(query.Text) && !query.IsKeyboardFocusWithin
            ? Visibility.Visible : Visibility.Collapsed; };
        query.IsKeyboardFocusWithinChanged+=delegate {updateHint();};updateHint();
        searchBox.Children.Add(hintText);
        var bar=Pair(searchBox,Line(ActionButton("搜索",search),tags,
            ActionButton("新建关系",()=>RelationEditor(null),"Primary","AddRelation")));
        bar.Margin=new Thickness(0,0,0,14);
        DockPanel.SetDock(bar,Dock.Top); body.Children.Add(bar);
        var foot=Caption((projectStrict ? "严格隔离 · 仅显示本项目图谱。" : "普通项目共用图谱。")+"标签关联仅来自当前项目。",0);
        DockPanel.SetDock(foot,Dock.Bottom);body.Children.Add(foot);
        var area=new DockPanel();
        var top=Pair(T(Str(graph,"entities")+" 个节点   ·   "+Str(graph,"facts")+" 条关系   ·   "+Str(graph,"tag_edges")+" 条标签关联",13,"#476467"),
            Line(ActionButton("−",()=>Zoom(0.8),"B"),ActionButton("＋",()=>Zoom(1.25),"B"),
                ActionButton("复位",()=>LayoutGraph(),"B")));
        DockPanel.SetDock(top,Dock.Top); area.Children.Add(top);
        var hint=Caption("点击展开相邻节点，拖动节点或画布，滚轮缩放。",6);
        DockPanel.SetDock(hint,Dock.Bottom);area.Children.Add(hint);
        var dots=new DrawingBrush {
            ViewportUnits=BrushMappingMode.Absolute,Viewport=new Rect(0,0,21,21),
            ViewboxUnits=BrushMappingMode.Absolute,Viewbox=new Rect(0,0,21,21),TileMode=TileMode.Tile,
            Drawing=new GeometryDrawing(Color("#D9E6E4"),null,new EllipseGeometry(new Point(10,10),1.1,1.1))
        };
        viewport=new Grid {ClipToBounds=true,Background=dots,MinHeight=200,Margin=new Thickness(0,8,0,0)};
        space=new Canvas {HorizontalAlignment=HorizontalAlignment.Left,VerticalAlignment=VerticalAlignment.Top};
        scale=new ScaleTransform();translate=new TranslateTransform();
        var trans=new TransformGroup(); trans.Children.Add(scale);trans.Children.Add(translate);
        space.RenderTransform=trans;
        viewport.Children.Add(space);
        viewport.SizeChanged+=delegate {LayoutGraph();};
        viewport.MouseWheel+=(s,e)=> {Zoom(e.Delta>0?1.15:1/1.15);e.Handled=true;};
        Point anchor=new Point();Point pan=new Point();
        viewport.MouseLeftButtonDown+=(s,e)=>{
            anchor=e.GetPosition(viewport);pan=new Point(translate.X,translate.Y);viewport.CaptureMouse();
        };
        viewport.MouseMove+=(s,e)=>{
            if(!viewport.IsMouseCaptured)return;
            Vector delta=e.GetPosition(viewport)-anchor;
            translate.X=pan.X+delta.X;translate.Y=pan.Y+delta.Y;
        };
        viewport.MouseLeftButtonUp+=delegate {if(viewport.IsMouseCaptured)viewport.ReleaseMouseCapture();};
        if(graphFocus=="") {
            var center=Stack(Mark("\uE8CE","#DDF2EC","#0C806D",52),
                T(graphQuery==""?"从一条关系开始":"未找到匹配的节点",17,"#22514D",true),
                Caption(graphQuery==""?"点击右上角「新建关系」，连接两个实体。":"清空搜索或选择其他节点。"));
            center.Children[1].SetValue(FrameworkElement.MarginProperty,new Thickness(0,12,0,0));
            center.VerticalAlignment=VerticalAlignment.Center;center.HorizontalAlignment=HorizontalAlignment.Center;
            ((TextBlock)center.Children[1]).TextAlignment=TextAlignment.Center;
            viewport.Children.Add(center);
        }
        area.Children.Add(viewport);
        inspector=new StackPanel();
        body.Children.Add(Split(Card(area,15),Card(Scroll(inspector),15),65));
        Present(body,false);
        Inspect();
    }

    private void FocusOn(string name) {
        graphFocus=name; graphQuery=""; graphPage=0; OpenFeature("Graph");
    }
    private void Zoom(double factor) {
        double value=Math.Max(.5,Math.Min(3,scale.ScaleX*factor));
        double relative=value/scale.ScaleX;
        translate.X=viewport.ActualWidth/2+(translate.X-viewport.ActualWidth/2)*relative;
        translate.Y=viewport.ActualHeight/2+(translate.Y-viewport.ActualHeight/2)*relative;
        scale.ScaleX=scale.ScaleY=value;
    }
    private void LayoutGraph() {
        if(graphFocus=="" || viewport.ActualWidth<5)return;
        scale.ScaleX=scale.ScaleY=1;translate.X=translate.Y=0;
        double x=viewport.ActualWidth/2, y=viewport.ActualHeight/2;
        locations.Clear();locations[graphFocus]=new Point(x,y);
        string[] names=Items(graph,"edges").Select(edge=>Str(edge,"other")).Distinct().Where(name=>name!=graphFocus).ToArray();
        for(int i=0;i<names.Length;i++) {
            double a=Math.PI*2*i/names.Length-(names.Length>2 ? Math.PI/2 : 0);
            locations[names[i]]=new Point(x+Math.Cos(a)*(x-58),y+Math.Sin(a)*(y-46));
        }
        DrawNodes();
    }
    private void DrawNodes() {
        space.Children.Clear();
        int index=0;
        var redraw=new List<Action>();
        foreach(var link in Items(graph,"edges").GroupBy(e=>Str(e,"other"))) {
            var relation=link.First();
            string a=Str(relation,"subject"), b=Str(relation,"object");
            if(a==b)continue;
            var line=new System.Windows.Shapes.Line {Stroke=Color("#96BCB5"),StrokeThickness=1.6};
            var tip=new Polygon{Fill=Color("#548D84")};
            string text=Str(relation,"predicate");
            var badge=new Border{Child=T(Summary(text,7)+(link.Count()>1?" +"+(link.Count()-1):""),12,"#49716E"),
                Background=Brushes.White,Padding=new Thickness(3,1,3,1),CornerRadius=new CornerRadius(5),ToolTip=text};
            badge.Measure(new Size(95,40));
            space.Children.Add(line);space.Children.Add(tip);space.Children.Add(badge);
            redraw.Add(delegate {
                Point from=locations[a], to=locations[b];
                line.X1=from.X;line.Y1=from.Y;line.X2=to.X;line.Y2=to.Y;
                Vector vec=to-from;
                if(vec.Length<10) {tip.Visibility=Visibility.Hidden;return;}
                tip.Visibility=Visibility.Visible;
                vec.Normalize();
                var perp=new Vector(-vec.Y,vec.X);
                Point p=to-vec*(b==graphFocus?51:Math.Min(51,26/Math.Max(.01,Math.Abs(vec.Y))));
                tip.Points=new PointCollection{p,p-vec*9+perp*4,p-vec*9-perp*4};
                Canvas.SetLeft(badge,(from.X+to.X-badge.DesiredSize.Width)/2);
                Canvas.SetTop(badge,(from.Y+to.Y-badge.DesiredSize.Height)/2);
            });
        }
        foreach(string name in locations.Keys) {
            bool main=name==graphFocus;
            var label=T(Summary(name,main?12:10),main?15:13,main?"White":"#244344",true);
            label.TextAlignment=TextAlignment.Center;label.TextTrimming=TextTrimming.CharacterEllipsis;label.MaxHeight=40;
            string accent=palette[index++%palette.Length];
            var node=new Border{Width=main?94:98,Height=main?94:49,CornerRadius=new CornerRadius(main?48:17),
                Background=Color(main?"#0C8170":"#FFFFFF"),BorderBrush=Color(main?"#CBECE3":accent),BorderThickness=new Thickness(main?5:1.6),
                Child=label,ToolTip=name+"   ·   点击聚焦，按住拖动",Cursor=Cursors.Hand,Padding=new Thickness(6,2,6,2)};
            Point start=new Point(),origin=new Point();
            node.MouseLeftButtonDown+=(s,e)=>{
                start=e.GetPosition(viewport);origin=locations[name];node.CaptureMouse();e.Handled=true;
            };
            node.MouseMove+=(s,e)=>{
                if(!node.IsMouseCaptured)return;
                Vector delta=(e.GetPosition(viewport)-start)/scale.ScaleX;
                if(delta.Length<3)return;
                locations[name]=origin+delta;
                Canvas.SetLeft(node,locations[name].X-node.Width/2);Canvas.SetTop(node,locations[name].Y-node.Height/2);
                foreach(var move in redraw)move();
            };
            node.MouseLeftButtonUp+=(s,e)=>{
                if(!node.IsMouseCaptured)return;
                node.ReleaseMouseCapture();e.Handled=true;
                if((e.GetPosition(viewport)-start).Length<4)FocusOn(name);
            };
            Place(space,node,locations[name].X-node.Width/2,locations[name].Y-node.Height/2);
        }
        foreach(var move in redraw)move();
    }

    private void Inspect() {
        var list=inspector.Children; list.Clear();
        if(graphFocus=="") {
            list.Add(T("关系示例",17,"#18393C",true));
            list.Add(Caption("项目  →  使用  →  数据库\n\n你可以手动添加实体间的关系，也可以先为记忆添加标签，图谱会显示分类与标签之间的连接。",13));
            return;
        }
        list.Add(T(graphFocus,18,"#0D6E60",true));
        list.Add(Caption(Str(graph,"degree")+" 条关联"));
        foreach(var edge in Items(graph,"edges")) {
            var other=Str(edge,"other");
            var text=Str(edge,"subject")==graphFocus ? Str(edge,"predicate")+"   →   "+other : other+"   →   "+Str(edge,"predicate");
            var button=ActionButton("",()=>FocusOn(other),"B");
            button.Content=T(Summary(text,38),13,"#0A7068",true);button.ToolTip=text;
            button.HorizontalContentAlignment=HorizontalAlignment.Left;button.Height=Double.NaN;
            button.Padding=new Thickness(0,6,0,6);button.Margin=new Thickness(0,8,0,0);list.Add(button);
            if(Str(edge,"id")!="")list.Add(Line(ActionButton("编辑",()=>RelationEditor(edge),"Outlined"),
                ActionButton("移除",()=>RemoveRelation(edge),"B")));
        }
        int degree=Convert.ToInt32(graph["degree"]);
        if(degree>10) {
            var prev=ActionButton("上一页",()=>{graphPage--;OpenFeature("Graph");});
            var next=ActionButton("下一页",()=>{graphPage++;OpenFeature("Graph");});
            prev.IsEnabled=graphPage>0;next.IsEnabled=(graphPage+1)*10<degree;
            list.Add(Line(prev,next));
        }
        var notes=Items(graph,"related");
        var related=T("相关记忆",15,"#18393C",true);related.Margin=new Thickness(0,21,0,4);list.Add(related);
        if(notes.Count==0)list.Add(Caption("当前分组中暂无提及此节点的记忆。"));
        foreach(var note in notes) {
            var action=ActionButton("",()=>Locate(Str(note,"id")),"B");
            action.Margin=new Thickness(0,5,0,0);action.Height=Double.NaN;action.Padding=new Thickness(8);
            action.Background=Color("#F1F6F6");
            action.HorizontalContentAlignment=HorizontalAlignment.Stretch;
            action.Content=T(Summary(Str(note,"content"),56),13);list.Add(action);
        }
    }

    private void RelationEditor(Map edge) {
        inspector.Children.Clear();
        var start=new TextBox{Name="GraphSubject",Text=edge==null?graphFocus:Str(edge,"subject"),MaxLength=150};
        var relation=new TextBox{Name="GraphRelation",Text=Str(edge,"predicate"),MaxLength=150};
        var end=new TextBox{Name="GraphObject",Text=Str(edge,"object"),MaxLength=150};
        var inputs=Stack(T(edge==null?"新建关系":"编辑关系",17,"#19383A",true),
            Caption("起点实体",16),Field(start),Caption("关系",14),Field(relation),Caption("终点实体",14),Field(end));
        var save=ActionButton("保存",async delegate {
            await Execute("保存关系",async ()=>{
                var response=await db.Send(new {op="graph_save",id=Str(edge,"id"),
                    subject=start.Text,predicate=relation.Text,@object=end.Text});
                graphFocus=Str(response,"focus");graphPage=0;graphQuery="";await GraphData();
                Toast(Str(response,"message"));
            });
        },"Primary","SaveRelation");
        var buttons=Line(ActionButton("取消",Inspect,"B"),save);buttons.Margin=new Thickness(0,17,0,0);
        inputs.Children.Add(buttons);inspector.Children.Add(inputs);start.Focus();
    }
    private async void RemoveRelation(Map edge) {
        if(!Confirm("从整个数据目录的图谱中移除这条关系？原记忆不变。\n\n"+
            Str(edge,"subject")+" → "+Str(edge,"predicate")+" → "+Str(edge,"object")))return;
        await Execute("移除关系",async ()=>{
            await db.Send(new {op="graph_delete",id=Str(edge,"id")});
            graphFocus="";graphPage=0;graphQuery="";await GraphData();Toast("已移除关系");
        });
    }
}
