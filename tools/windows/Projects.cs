// Project handoff, fact arbitration and per-memory provenance in the local WPF client.
using System;
using System.Collections.Generic;
using System.Linq;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using Map = System.Collections.Generic.Dictionary<string, object>;

internal sealed partial class DesktopApp {
    private string projectName=Launcher.Wing;
    private bool projectStrict, handoffDirty;
    private int timelineOffset, reviewOffset;
    private static readonly string[] fieldKeys={"goal","progress","completed","next_steps","constraints","decisions","blockers","verification"};
    private static readonly string[] fieldLabels={"项目目标","当前进度","已完成","下一步","约束与偏好","有效决定","待解决","最近验证"};
    private static string NiceProject(string wing) {return wing=="global"?"全局":wing;}
    private static string SourceLabel(string key) {
        switch(key) {
            case "user":return "用户记录";
            case "user_edit":return "用户更正";
            case "assistant_inference":return "AI 推测";
            case "assistant_summary":return "自动摘要";
            case "test_run":return "实测结果";
            case "document":return "导入文档";
            case "config":return "配置文件";
            case "code":return "项目代码";
            default:return "普通记录";
        }
    }
    private static string TrustLabel(string key) {
        switch(key) {
            case "confirmed":return "已确认";
            case "rejected":return "已否定";
            case "superseded":return "已被替代";
            case "pending":return "待核实";
            case "stale":return "需复查";
            case "disputed":return "存在异议";
            case "conflict":return "冲突待选";
            default:return "已记录";
        }
    }
    private static WrapPanel Actions(params UIElement[] children) {
        var p=new WrapPanel {Margin=new Thickness(-7,9,0,0)};
        foreach(var c in children) {
            var b=c as FrameworkElement;
            if(b!=null)b.Margin=new Thickness(7,2,0,4);
            p.Children.Add(c);
        }
        return p;
    }
    private static TextBlock Body(string text) {
        var t=T(text,14,"#28484A"); t.LineHeight=23;
        t.Margin=new Thickness(0,8,0,0);return t;
    }
    private static Border TagLabel(string text,bool warning=false) {
        return new Border {Background=Color(warning?"#FFF1DB":"#E2F4EE"),CornerRadius=new CornerRadius(6),
            Padding=new Thickness(10,5,10,5),VerticalAlignment=VerticalAlignment.Center,
            Child=T(text,12,warning?"#965117":"#076F60",true)};
    }
    private void ProjectLabel(Map d) {
        if(!String.IsNullOrWhiteSpace(Str(d,"wing")))projectName=Str(d,"wing");
        if(d.ContainsKey("strict"))projectStrict=Convert.ToBoolean(d["strict"]);
        Label("ActiveProject").Text=NiceProject(projectName);
        Label("ActiveProject").ToolTip=projectName;
        Label("ProjectScope").Text=projectStrict?"当前项目 · 隔离":"当前项目";
    }
    private bool LeaveHandoff() {
        if(!handoffDirty) return true;
        if(!Confirm("交接卡有未保存的内容。确定放弃本次修改？")) return false;
        handoffDirty=false;return true;
    }
    private async void SwitchProject(string target,bool create,bool strict) {
        if(String.IsNullOrWhiteSpace(target)) {Toast("请输入项目名称。",true);return;}
        await Execute(create?"创建项目":"切换项目",async ()=>{
            var data=await db.Send(new {op=create?"project_create":"project_switch",target=target.Trim(),strict=strict});
            ProjectLabel(data);
            current=null;historyItem=null;selected="";rows.Clear();evidence.Clear();
            graphFocus="";graphQuery="";graphPage=0;pendingFiles=new string[0];
            ResetFilter("",false);SwitchPage("Home");
            await DrawPage("Home");Toast("已切换到 "+NiceProject(projectName)+"。已连接的 AI 客户端仍沿用原配置。");
        });
    }
    private void ProjectList(Map data) {
        ProjectLabel(data);
        var add=new TextBox{Name="NewProjectName",MaxLength=80,VerticalContentAlignment=VerticalAlignment.Center};
        var protect=new CheckBox {Content="启用严格隔离",IsChecked=true,Margin=new Thickness(0,12,0,3),Foreground=Color("#254E51")};
        var create=ActionButton("创建并切换",()=>SwitchProject(add.Text,true,protect.IsChecked==true),"Primary","CreateProject");
        var policy=ActionButton(projectStrict?"改为普通项目":"启用严格隔离",()=>
            RunChange("设置隔离",new {op="project_policy",strict=!projectStrict},
              projectStrict?"切换后可见普通项目的共享图谱和允许复用的经验。私有图谱保留，再次开启隔离后可见。":
              "此项目改用独立图谱，并停止跨项目共享。原共享图谱仍由普通项目使用，已有关系不会自动迁入。"),
              "Outlined","ChangeIsolation");
        var intro=Card(Stack(
            Pair(T(NiceProject(projectName),22,"#0C4748",true),TagLabel(projectStrict?"严格隔离":"普通项目")),
            Body(projectStrict?"读写本项目的独立图谱，不接收或分享其他项目的记忆。":"普通项目可以共享图谱、相关排错经验和指定的记忆。"),
            Actions(ActionButton("继续上次工作",()=>OpenFeature("Handoff"),"Primary","GoHandoff"),policy,
                ActionButton("待确认",()=>OpenFeature("Review")))),19,"#E9F7F3");
        var items=Items(data,"items");
        var left=Stack(T("项目列表  ·  "+items.Count,16,"#193A3E",true));
        foreach(var item in items) {
            string wing=Str(item,"wing");bool active=wing==projectName;
            var title=T(NiceProject(wing),15,active?"#087566":"#18393C",true);
            var info=Caption((Convert.ToBoolean(item["strict"])?"严格隔离":"普通项目")+"   ·   "+Str(item,"count")+" 条记忆",3);
            var go=ActionButton("切换",()=>SwitchProject(wing,false,false),"Outlined",wing=="global"?"SwitchGlobal":null);
            go.Tag=wing;
            var entry=Pair(Stack(title,info),active ? (UIElement)TagLabel("当前") : go);
            entry.Margin=new Thickness(0,16,0,4);
            left.Children.Add(entry);
        }
        var right=Stack(Card(Stack(T("新建项目",16,"#153839",true),Caption("用简短名称区分不同工作。",8),
            Field(add),protect,Actions(create))),
            Card(Stack(T("在 AI 客户端使用",15,"#194041",true),
             Caption("切换只影响当前桌面。请在 AI 客户端页核对配置，确认写入后重启对应客户端。",8),
             Actions(ActionButton("前往配置",()=>OpenFeature("Clients"))))),
            Card(Stack(T("移动与共享",15,"#194041",true),
             Caption("打开一条记忆，选择“版本与反馈”。移动会保留版本链，默认仅目标项目可见。",8))));
        Present(Stack(intro,Split(Card(left),right,55)));
    }
    private async void SaveCard(string revision,Dictionary<string,TextBox> boxes) {
        var values=boxes.ToDictionary(x=>x.Key,x=>x.Value.Text.Trim());
        await Execute("保存交接卡",async ()=>{
            var result=await db.Send(new {op="checkpoint",fields=values,expected_revision=revision});
            if(!Convert.ToBoolean(result["updated"])) {Toast(Str(result,"message"),true);return;}
            handoffDirty=false;
            await DrawPage("Handoff");
            Toast("交接卡已保存。");
        });
    }
    private async void PreviewEvidence(string query,TextBlock output) {
        if(String.IsNullOrWhiteSpace(query)){Toast("请输入想让 AI 找回的问题。",true);return;}
        await Execute("预览上下文",async ()=>{
            var data=await db.Send(new {op="preview_context",query=query.Trim(),limit=5,max_tokens=2000},300);
            string text=Str(data,"text");
            output.Text=text.Length==0?"没有足够依据。可再补充项目、对象或时间。":text;
        });
    }
    private void Handoff(Map d) {
        ProjectLabel(d);handoffDirty=false;
        var fields=d["manual"] as Map;
        var live=d["fields"] as Map;
        var boxes=new Dictionary<string,TextBox>();
        var outdated=((System.Collections.IEnumerable)d["outdated_fields"]).Cast<string>().ToList();
        var title=Pair(T(NiceProject(projectName),21,"#104748",true),
            TagLabel(Str(d,"saved_at")==""?"尚未保存交接卡":"已保存  "+DateLabel(Str(d,"saved_at"))));
        var summary=Card(Stack(title,Caption("对 AI 说“继续上次的项目”即可请求交接。请先接入 AI 客户端，空白栏由当前有效记忆补充。",8)),17,"#E7F6F1");
        var edit=Stack(Pair(T("编辑交接卡",17,"#193B3E",true),ActionButton("保存",()=>SaveCard(Str(d,"revision"),boxes),"Primary","SaveHandoff")),
            Caption("记录已确认进展。未完成的工作放在“下一步”。",6));
        for(int i=0;i<fieldKeys.Length;i++){
            string key=fieldKeys[i];
            var label=T(fieldLabels[i],13,"#39565A",true);
            label.Margin=new Thickness(0,13,0,6);
            var box=new TextBox{Name="State_"+key,Text=Str(fields,key),MaxLength=4000,AcceptsReturn=true,
                TextWrapping=TextWrapping.Wrap,VerticalScrollBarVisibility=ScrollBarVisibility.Auto,Padding=new Thickness(0,7,0,5)};
            System.Windows.Automation.AutomationProperties.SetName(box,fieldLabels[i]);
            box.TextChanged+=delegate {handoffDirty=true;};
            boxes.Add(key,box);edit.Children.Add(label);edit.Children.Add(Field(box,59));
            if(outdated.Contains(key)) {
                var staleHint=T("草稿与当前记录不一致，预览已排除本栏。请先核实再保存。",12,"#995313");
                staleHint.Margin=new Thickness(0,4,0,0);edit.Children.Add(staleHint);
            } else if(Str(fields,key)=="" && Str(live,key)!="") edit.Children.Add(Caption("自动补充 · "+Summary(Str(live,key),55),3));
        }
        edit.Children.Add(Actions(ActionButton("保存交接卡",()=>SaveCard(Str(d,"revision"),boxes),"Primary")));
        var q=new TextBox{Name="PreviewQuery",Text="继续上次的项目",VerticalContentAlignment=VerticalAlignment.Center};
        var answer=Body(Str(d,"text")==""?"尚未记录目标和进度，请在左侧填写。":Str(d,"text"));
        answer.Name="ContextPreview";
        var query=Card(Stack(T("下次会话预览",17,"#173C3E",true),
            Caption("预览只读取已保存的内容，不会增加使用次数。",7),Field(q),
            Actions(ActionButton("预览上下文",()=>PreviewEvidence(q.Text,answer),"Outlined","PreviewContext"),
                    ActionButton("复制",()=>Copy(answer.Text),"B")),
            new Border{Background=Color("#F0F7F6"),CornerRadius=new CornerRadius(8),Margin=new Thickness(0,10,0,0),
                Padding=new Thickness(13,3,13,13),Child=answer}));
        var warning=Card(Stack(T("仍待确认  ·  "+Str(d,"conflicts")+" 组冲突",15,"#725326",true),
             Caption("未裁定的冲突不会直接作为当前事实提供给 AI。"),
             Actions(ActionButton("查看待确认",()=>OpenFeature("Review")))),16,"#FFF9EC");
        Present(Stack(summary,Split(Card(edit),Stack(query,warning),52)));
    }

    private async void ApplyReview(object request,string prompt,bool detail) {
        if(prompt!=null && !Confirm(prompt))return;
        await Execute("更新记忆",async ()=>{
            var result=await db.Send(request,180);
            if(detail) await DrawPage("Insight");
            else await DrawPage("Review");
            UpdateCounters(await db.Send(new {op="dashboard"}));
            Toast(Str(result,"message"));
        });
    }
    private Button FeedbackButton(Map info,string key,string action,string label,bool detail,string id=null) {
        string msg=action=="reject"?"将这条记忆标为已否定？正文保留，检索和项目交接不再使用。":
            action=="confirm"?"确认这条记录的内容属实，并允许它参与当前上下文？":null;
        return ActionButton(label,()=>ApplyReview(new {op="feedback",id=key,action=action,
            expected_revision=Str(info,"revision")},msg,detail),action=="confirm"?"Primary":"Outlined",id);
    }
    private Border Pager(int offset,int total,Action<int> change) {
        var prev=ActionButton("上一页",()=>change(Math.Max(0,offset-12)));
        var next=ActionButton("下一页",()=>change(offset+12));
        prev.IsEnabled=offset>0;next.IsEnabled=total>offset+12;
        return Card(Pair(Caption((offset+1)+" – "+Math.Min(offset+12,total)+" / "+total),Line(prev,next)),10);
    }
    private void ReviewPage(Map data) {
        var conflicts=Items(data,"conflicts");
        var review=Items(data,"review");
        int total=conflicts.Count+review.Count;
        if(reviewOffset>=total)reviewOffset=0;
        var board=Stack(Card(Stack(Pair(T("逐条核对记忆",18,"#124846",true),TagLabel(
            conflicts.Count+" 组冲突  ·  "+review.Count+" 条记录",total>0)),
            Caption("只选择有依据的版本。被替代的内容会保留在版本链中，AI 推测需要你确认后才能用作事实。",7)),17,"#ECF7F4"));
        if(total==0)board.Children.Add(Blank("目前没有待确认记录","新发现的冲突、推测及被否定的记录会集中在这里。","\uE73E"));
        int index=0;
        foreach(var problem in conflicts) {
            int at=index++;if(at<reviewOffset || at>=reviewOffset+12)continue;
            string title=Str(problem,"key"),scope=Str(problem,"scope");
            bool hasWinner=Convert.ToBoolean(problem["resolved_by_trust"]);
            var choices=Stack(Pair(T(title,17,"#193D40",true),TagLabel(hasWinner?"有优先依据":"需选择版本",true)),
                Caption(RoomName(Str(problem,"room"))+(scope==""?"":"  ·  "+scope)));
            foreach(var row in Items(problem,"items")){
                string id=Str(row,"id"),token=Str(problem,"conflict_id");
                var btn=ActionButton("设为生效版本",()=>ApplyReview(
                    new {op="resolve_conflict",id=id,conflict_id=token},
                    "确认这一条为当前版本？同一项目和适用范围内的其他冲突项将保留为历史。",false),"Primary");
                var label=Caption(SourceLabel(Str(row,"source_type"))+" · "+TrustLabel(Str(row,"status")));
                choices.Children.Add(Card(Stack(Body(Str(row,"content")),Pair(label,
                    Line(ActionButton("查看",()=>Locate(id),"B"),btn))),13,"#F5F8F9"));
            }
            board.Children.Add(Card(choices));
        }
        foreach(var item in review) {
            int at=index++;if(at<reviewOffset || at>=reviewOffset+12)continue;
            Map row=item;string key=Str(item,"id");
            var controls=Actions(ActionButton("查看原文",()=>Locate(key),"B"),
                FeedbackButton(row,key,"confirm","确认属实",false));
            if(Str(item,"status")!="rejected")controls.Children.Add(FeedbackButton(row,key,"reject","否定",false));
            board.Children.Add(Card(Stack(
                Pair(T(RoomName(Str(item,"room"))+" · "+SourceLabel(Str(item,"source_type")),14,"#395556",true),
                     TagLabel(TrustLabel(Str(item,"status")),true)),Body(Summary(Str(item,"content"),600)),controls)));
        }
        if(total>12)board.Children.Add(Pager(reviewOffset,total,v=>{reviewOffset=v;OpenFeature("Review");}));
        Present(board);
    }
    private async void MoveNote(string key,Map info,string target){
        if(String.IsNullOrWhiteSpace(target))return;
        if(!Confirm("将这条记忆及其关联版本移动到“"+NiceProject(target)+"”？原项目不再显示，默认不共享。手工图谱关系不会移动。"))return;
        await Execute("移动记忆",async ()=>{
            await db.Send(new {op="project_move",id=key,target=target,expected_revision=Str(info,"revision")});
            historyItem=null;current=null;ResetFilter("",false);SwitchPage("");await LoadPage("");
            Toast("已移到 "+NiceProject(target));
        });
    }
    private void Insight(Map data) {
        var info=(Map)data["info"];
        string key=Str(info,"id"),state=Str(info,"status"),scope=Str(info,"share_policy");
        var title=Pair(Stack(T(Str(data,"source_label")+" · "+TrustLabel(state),18,"#184943",true),
            Caption(Str(info,"last_verified_at")==""?"尚无确认时间":"最近核对  "+DateLabel(Str(info,"last_verified_at")))),
            Line(ActionButton("编辑历史",()=>OpenFeature("History")),ActionButton("返回原文",()=>Locate(key))));
        var bar=Actions();
        if(state!="rejected" && state!="superseded") {
            bar.Children.Add(FeedbackButton(info,key,"useful","有帮助",true,"MarkUseful"));
            bar.Children.Add(FeedbackButton(info,key,"reject","否定",true,"RejectNote"));
        }
        if(state!="superseded" && state!="confirmed")bar.Children.Add(FeedbackButton(info,key,"confirm","确认属实",true,"ConfirmNote"));
        string[] indices={"retrieval_count","injection_count","useful_count","correction_count","rejection_count"};
        string[] names={"检索返回","用于上下文","有用反馈","更正","否定"};
        var details=new System.Windows.Controls.Primitives.UniformGrid{Columns=5,Margin=new Thickness(0,19,0,5)};
        for(int i=0;i<5;i++)details.Children.Add(Stack(T(Str(info,indices[i]),21,"#0F625E",true),Caption(names[i],1)));
        var board=Stack(Card(Stack(title,details,bar),18,"#EDF8F4"));
        var sharing=Stack(T("共享范围",15,"#193A3E",true),
            Caption(projectStrict?"当前项目为严格隔离，无法跨项目共享。":scope=="shared"?"允许其他普通项目按相关性检索。":
                        scope=="private"?"仅当前项目可见。":"默认规则 · 排错经验可复用，普通记忆留在项目内。"));
        if(!projectStrict){
            sharing.Children.Add(Actions(ActionButton("仅本项目",()=>ApplyReview(new {op="project_share",id=key,
                policy="private",expected_revision=Str(info,"revision")},null,true)),
                ActionButton("允许复用",()=>ApplyReview(new {op="project_share",id=key,policy="shared",
                    expected_revision=Str(info,"revision")},"允许其他非隔离项目检索这条记忆？",true))));
        }
        var move=Stack(T("移动到项目",15,"#193A3E",true),Caption("移动会保留版本并关闭该记录的共享。"));
        var projects=Items(data,"projects").Where(p=>Str(p,"wing")!=projectName).ToList();
        if(projects.Count==0) move.Children.Add(Actions(ActionButton("新建项目",()=>OpenFeature("Projects"))));
        else {
            var target=new ComboBox{Name="MoveTarget",Height=34,VerticalContentAlignment=VerticalAlignment.Center,
                ItemsSource=projects.Select(p=>NiceProject(Str(p,"wing"))).ToArray(),SelectedIndex=0};
            var start=ActionButton("移动",()=>{if(target.SelectedIndex>=0)MoveNote(key,info,Str(projects[target.SelectedIndex],"wing"));},"Outlined","MoveNote");
            var box=Pair(target,start);box.Margin=new Thickness(0,11,0,0);move.Children.Add(box);
        }
        board.Children.Add(Split(Card(sharing),Card(move),53));
        var factName=new TextBox{Name="FactName",Text=Str(info,"fact_key"),MaxLength=120,VerticalContentAlignment=VerticalAlignment.Center};
        var condition=new TextBox{Name="FactScope",Text=Str(info,"fact_scope"),MaxLength=120,VerticalContentAlignment=VerticalAlignment.Center};
        var detail=new Expander { Header="事实名与适用条件",IsExpanded=state=="conflict" || state=="disputed"};
        var update=ActionButton("保存条件",()=>ApplyReview(new {op="note_scope",id=key,fact_key=factName.Text,
            fact_scope=condition.Text,expected_revision=Str(info,"revision")},null,true),"Outlined","SaveScope");
        detail.Content=Stack(Caption("给同一个设置填写相同名称。生产和测试等不同条件分别填写，避免误判冲突。"),
            Split(Stack(Caption("事实名，例如数据库",10),Field(factName)),Stack(Caption("适用条件，例如测试环境",10),Field(condition)),50),Actions(update));
        if(state!="superseded")board.Children.Add(Card(detail,14));
        var items=Items(data,"items");
        if(timelineOffset>=items.Count)timelineOffset=0;
        board.Children.Add(Pair(T("版本链",17,"#183638",true),Caption(items.Count+" 个版本  ·  由新到旧",0)));
        int n=0;
        foreach(var row in items.Skip(timelineOffset).Take(12)){
            bool active=Convert.ToBoolean(row["current"]);
            string ends=DateLabel(Str(row,"to"));
            string span=DateLabel(Str(row,"from"))+(ends==""?"":"  至  "+ends);
            var head=Pair(T(span,13,"#3A6165",true),TagLabel(active?"当前":ends!=""?"历史":TrustLabel(Str(row,"verification")),!active));
            var content=Body(Str(row,"content"));
            var tile=Stack(head,new ScrollViewer {Content=content,MaxHeight=165,VerticalScrollBarVisibility=ScrollBarVisibility.Auto},
                Caption(SourceLabel(Str(row,"source_type"))+"  ·  "+Str(row,"reason")));
            if(!active && ends!="" && items.Count(x=>Convert.ToBoolean(x["current"]))==1) {
                string vid=Str(row,"version_id");
                tile.Children.Add(Actions(ActionButton("恢复为新版本",()=>ApplyReview(new {op="restore_version",id=key,
                    version_id=vid,expected_revision=Str(data,"revision")},"将该内容恢复为最新版本？当前正文仍会保留在历史记录中。",true),
                    "Outlined","RestoreTimeline"+n)));
            }
            var block=Card(tile,16,active?"#F2FBF8":"White");
            block.Margin=new Thickness(0,12,0,1);board.Children.Add(block);n++;
        }
        if(items.Count>12)board.Children.Add(Pager(timelineOffset,items.Count,v=>{timelineOffset=v;OpenFeature("Insight");}));
        Present(board);
    }
}
