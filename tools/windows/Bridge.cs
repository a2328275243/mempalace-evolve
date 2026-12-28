using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Threading.Tasks;
using System.Web.Script.Serialization;

// The desktop worker connects to the shared local database service over IPC.
internal sealed class Bridge : IDisposable {
    private Process child;
    private StreamWriter input;
    private readonly JavaScriptSerializer json = new JavaScriptSerializer { MaxJsonLength = 64 * 1024 * 1024 };
    private readonly object gate = new object();
    private bool disposed;

    private void Start() {
        child = Process.Start(Launcher.Worker());
        child.ErrorDataReceived += delegate { }; // drain logs separately from JSON responses
        child.BeginErrorReadLine();
        input = new StreamWriter(child.StandardInput.BaseStream, new UTF8Encoding(false)) { AutoFlush = true };
    }

    private void StopWorker() {
        if (child == null) return;
        try {
            if (!child.HasExited) {
                // EOF lets the worker finish a pending write and close Chroma cleanly.
                input.Close();
            }
        } catch (IOException) { }
        try {
            if (!child.WaitForExit(3500)) child.Kill();
        } catch (InvalidOperationException) { }
        finally { child.Dispose(); child = null; input = null; }
    }

    internal Task<Dictionary<string, object>> Send(object request, int seconds = 90) {
        return Task.Run(() => {
            lock (gate) {
                if (disposed) throw new ObjectDisposedException("MemPalace");
                if (child == null || child.HasExited) {
                    if (child != null) child.Dispose();
                    Start();
                }
                string payload = json.Serialize(request);
                var writer = input;
                var reader = child.StandardOutput;
                var answer = Task.Run(() => {
                    writer.WriteLine(payload);
                    return reader.ReadLine();
                });
                if (Task.WaitAny(new Task[] {answer},TimeSpan.FromSeconds(seconds)) < 0) {
                    // Do not block on a pipe write when the worker stopped reading.
                    try { if (!child.HasExited) child.Kill(); }
                    catch (InvalidOperationException) { }
                    finally { child.Dispose(); child = null; input = null; }
                    throw new TimeoutException("本地服务响应超时。请先刷新，确认是否已保存，再重试。");
                }
                string line = answer.GetAwaiter().GetResult();
                if (line == null) throw new IOException("未能连接本地记忆库。请检查安装是否完整，或关闭占用数据目录的其他程序后重试。");
                var result = json.Deserialize<Dictionary<string, object>>(line);
                if (result == null || !result.ContainsKey("ok") || !object.Equals(result["ok"], true))
                    throw new InvalidOperationException(result != null && result.ContainsKey("error") ?
                        Convert.ToString(result["error"]) : "记忆库没有返回有效结果。");
                return result;
            }
        });
    }

    public void Dispose() {
        lock (gate) {
            disposed = true;
            StopWorker();
        }
    }
}
