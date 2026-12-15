using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows.Forms;

namespace DocOps.Launcher
{
    internal static class Program
    {
        private const string MutexName = "Local\\DocOpsQA_Portable_Launcher";

        [STAThread]
        private static int Main(string[] args)
        {
            ServicePointManager.SecurityProtocol = SecurityProtocolType.Tls12;
            bool selfTest = false;
            string cliDataDir = "";

            for (int i = 0; i < args.Length; i++)
            {
                if (string.Equals(args[i], "--self-test", StringComparison.OrdinalIgnoreCase))
                {
                    selfTest = true;
                }
                else if (string.Equals(args[i], "--data-dir", StringComparison.OrdinalIgnoreCase) && i + 1 < args.Length)
                {
                    cliDataDir = args[++i];
                }
            }

            string portableRoot = Path.GetFullPath(AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\'));
            string pythonExe = Path.Combine(portableRoot, "runtime", "python.exe");
            string appDir = Path.Combine(portableRoot, "app");
            string serverScript = Path.Combine(appDir, "docops_server.py");

            if (selfTest)
            {
                return RunSelfTest(portableRoot, pythonExe, serverScript, cliDataDir);
            }

            bool createdNew;
            using (var mutex = new Mutex(true, MutexName, out createdNew))
            {
                if (!createdNew)
                {
                    MessageBox.Show(
                        "DocOps QA is already running. Check the system tray icon near the Windows clock.",
                        "DocOps QA",
                        MessageBoxButtons.OK,
                        MessageBoxIcon.Information);
                    return 0;
                }

                Application.EnableVisualStyles();
                Application.SetCompatibleTextRenderingDefault(false);

                if (!File.Exists(pythonExe) || !File.Exists(serverScript))
                {
                    MessageBox.Show(
                        "Portable runtime files are incomplete.\nExtract the entire DocOps-Portable-Windows-x64.zip archive before running DocOps.exe.",
                        "DocOps QA — Incomplete Package",
                        MessageBoxButtons.OK,
                        MessageBoxIcon.Error);
                    return 2;
                }

                string dataDir = ResolveOrChooseDataDir(portableRoot, cliDataDir);
                if (string.IsNullOrEmpty(dataDir))
                {
                    return 0;
                }

                using (var ctx = new LauncherContext(portableRoot, pythonExe, serverScript, dataDir))
                {
                    Application.Run(ctx);
                }
                return 0;
            }
        }

        private static int RunSelfTest(string portableRoot, string pythonExe, string serverScript, string cliDataDir)
        {
            if (!File.Exists(pythonExe) || !File.Exists(serverScript))
            {
                return 2;
            }
            string dataDir = string.IsNullOrEmpty(cliDataDir)
                ? Path.Combine(Path.GetTempPath(), "docops-selftest-" + Guid.NewGuid().ToString("N"))
                : cliDataDir;
            try
            {
                Directory.CreateDirectory(dataDir);
                var result = RunPythonCommand(pythonExe, serverScript, dataDir, "self-test", null, 20000);
                return result.ExitCode == 0 ? 0 : 3;
            }
            finally
            {
                if (string.IsNullOrEmpty(cliDataDir) && Directory.Exists(dataDir))
                {
                    try { Directory.Delete(dataDir, true); } catch { }
                }
            }
        }

        private static string LauncherConfigPath()
        {
            string localApp = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            return Path.Combine(localApp, "DocOps", "launcher.json");
        }

        private static bool IsDirectoryWritable(string path)
        {
            try
            {
                Directory.CreateDirectory(path);
                string probe = Path.Combine(path, ".write-check-" + Guid.NewGuid().ToString("N"));
                File.WriteAllText(probe, "ok");
                File.Delete(probe);
                return true;
            }
            catch
            {
                return false;
            }
        }

        private static string ResolveOrChooseDataDir(string portableRoot, string cliDataDir)
        {
            if (!string.IsNullOrEmpty(cliDataDir))
            {
                Directory.CreateDirectory(cliDataDir);
                return Path.GetFullPath(cliDataDir);
            }

            string cfgPath = LauncherConfigPath();
            var serializer = new JavaScriptSerializer();
            if (File.Exists(cfgPath))
            {
                try
                {
                    var saved = serializer.Deserialize<Dictionary<string, object>>(File.ReadAllText(cfgPath, Encoding.UTF8));
                    if (saved != null && saved.ContainsKey("data_dir"))
                    {
                        string existing = Convert.ToString(saved["data_dir"]);
                        if (!string.IsNullOrEmpty(existing) && IsDirectoryWritable(existing))
                        {
                            return existing;
                        }
                    }
                }
                catch { }
            }

            string portableData = Path.Combine(portableRoot, "data");
            string defaultData = IsDirectoryWritable(portableData)
                ? portableData
                : Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "DocOps", "data");

            using (var form = new FirstRunForm(defaultData))
            {
                if (form.ShowDialog() != DialogResult.OK)
                {
                    return "";
                }
                string chosen = form.SelectedPath;
                Directory.CreateDirectory(chosen);
                try
                {
                    Directory.CreateDirectory(Path.GetDirectoryName(cfgPath));
                    var obj = new Dictionary<string, string> { { "data_dir", chosen } };
                    File.WriteAllText(cfgPath, serializer.Serialize(obj), Encoding.UTF8);
                }
                catch { }
                return chosen;
            }
        }

        internal sealed class CommandResult
        {
            public int ExitCode;
            public string StdOut;
            public string StdErr;
        }

        internal static CommandResult RunPythonCommand(
            string pythonExe, string serverScript, string dataDir, string arguments, string stdinJson, int timeoutMs)
        {
            var psi = new ProcessStartInfo(pythonExe)
            {
                Arguments = string.Format("-B \"{0}\" --data-dir \"{1}\" {2}", serverScript, dataDir, arguments),
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                RedirectStandardInput = stdinJson != null,
                StandardOutputEncoding = Encoding.UTF8,
                StandardErrorEncoding = Encoding.UTF8
            };
            psi.EnvironmentVariables["PYTHONDONTWRITEBYTECODE"] = "1";
            psi.EnvironmentVariables["PYTHONUTF8"] = "1";

            using (var proc = Process.Start(psi))
            {
                if (stdinJson != null)
                {
                    using (var sw = new StreamWriter(proc.StandardInput.BaseStream, new UTF8Encoding(false)))
                    {
                        sw.Write(stdinJson);
                    }
                }
                string stdout = proc.StandardOutput.ReadToEnd();
                string stderr = proc.StandardError.ReadToEnd();
                if (!proc.WaitForExit(timeoutMs))
                {
                    try { proc.Kill(); } catch { }
                    return new CommandResult { ExitCode = -1, StdOut = stdout, StdErr = "Timed out." };
                }
                return new CommandResult { ExitCode = proc.ExitCode, StdOut = stdout, StdErr = stderr };
            }
        }
    }

    internal sealed class FirstRunForm : Form
    {
        private readonly TextBox _pathBox;
        public string SelectedPath { get { return _pathBox.Text.Trim(); } }

        public FirstRunForm(string defaultPath)
        {
            Text = "DocOps QA — Data Location";
            FormBorderStyle = FormBorderStyle.FixedDialog;
            MaximizeBox = false;
            MinimizeBox = false;
            StartPosition = FormStartPosition.CenterScreen;
            AutoScaleMode = AutoScaleMode.Dpi;
            ClientSize = new Size(520, 210);

            var intro = new Label
            {
                Left = 18,
                Top = 16,
                Width = 484,
                Height = 58,
                Text = "Choose where DocOps QA stores encrypted connection profiles, logs, and local configuration.\n"
                     + "Keeping data in a dedicated folder ensures future portable updates preserve your settings."
            };
            Controls.Add(intro);

            _pathBox = new TextBox { Left = 18, Top = 84, Width = 385, Text = defaultPath };
            Controls.Add(_pathBox);

            var browseBtn = new Button { Left = 412, Top = 82, Width = 90, Height = 28, Text = "Browse..." };
            browseBtn.Click += delegate
            {
                using (var dlg = new FolderBrowserDialog { SelectedPath = _pathBox.Text })
                {
                    if (dlg.ShowDialog(this) == DialogResult.OK)
                    {
                        _pathBox.Text = dlg.SelectedPath;
                    }
                }
            };
            Controls.Add(browseBtn);

            var okBtn = new Button { Left = 296, Top = 152, Width = 100, Height = 32, Text = "Start DocOps", DialogResult = DialogResult.OK };
            var cancelBtn = new Button { Left = 404, Top = 152, Width = 98, Height = 32, Text = "Cancel", DialogResult = DialogResult.Cancel };
            Controls.Add(okBtn);
            Controls.Add(cancelBtn);
            AcceptButton = okBtn;
            CancelButton = cancelBtn;
        }
    }

    internal sealed class LauncherContext : ApplicationContext
    {
        private readonly string _portableRoot;
        private readonly string _pythonExe;
        private readonly string _serverScript;
        private readonly string _dataDir;
        private readonly NotifyIcon _tray;
        private readonly JavaScriptSerializer _json = new JavaScriptSerializer();

        private Process _serverProc;
        private Process _tunnelProc;
        private int _port;
        private string _shutdownToken;
        private string _activeRemoteUrl = "";
        private string _activeRemoteHost = "";
        private string _activeRemotePin = "";

        public LauncherContext(string portableRoot, string pythonExe, string serverScript, string dataDir)
        {
            _portableRoot = portableRoot;
            _pythonExe = pythonExe;
            _serverScript = serverScript;
            _dataDir = dataDir;

            var menu = new ContextMenuStrip();
            menu.Items.Add("Open DocOps Window", null, delegate { OpenAppWindow(); });
            menu.Items.Add(new ToolStripSeparator());
            menu.Items.Add("PostgreSQL Profiles...", null, delegate { OpenPostgresDialog(); });
            menu.Items.Add("Remote Access (Cloudflare Tunnel)...", null, delegate { OpenCloudflareDialog(); });
            menu.Items.Add("System Diagnostics", null, delegate { ShowDiagnostics(); });
            menu.Items.Add(new ToolStripSeparator());
            menu.Items.Add("Open Data Folder", null, delegate { Process.Start("explorer.exe", _dataDir); });
            menu.Items.Add("Restart DocOps Service", null, delegate { RestartServer(false); });
            menu.Items.Add(new ToolStripSeparator());
            menu.Items.Add("Stop DocOps and Exit", null, delegate { ExitCleanly(); });

            _tray = new NotifyIcon
            {
                Icon = SystemIcons.Application,
                Text = "DocOps QA (Portable)",
                ContextMenuStrip = menu,
                Visible = true
            };
            _tray.DoubleClick += delegate { OpenAppWindow(); };

            StartServerAndOpen(true);
        }

        private static int FindFreeLoopbackPort(int preferred)
        {
            for (int candidate = preferred; candidate <= preferred + 20; candidate++)
            {
                try
                {
                    var listener = new TcpListener(IPAddress.Loopback, candidate);
                    listener.Start();
                    listener.Stop();
                    return candidate;
                }
                catch { }
            }
            var fallback = new TcpListener(IPAddress.Loopback, 0);
            fallback.Start();
            int assigned = ((IPEndPoint)fallback.LocalEndpoint).Port;
            fallback.Stop();
            return assigned;
        }

        private static string NewRandomToken()
        {
            var bytes = new byte[24];
            using (var rng = RandomNumberGenerator.Create())
            {
                rng.GetBytes(bytes);
            }
            return BitConverter.ToString(bytes).Replace("-", "").ToLowerInvariant();
        }

        private void StartServerAndOpen(bool openBrowser)
        {
            StopServer();
            _port = FindFreeLoopbackPort(8000);
            _shutdownToken = NewRandomToken();

            string extraArgs = string.IsNullOrEmpty(_activeRemoteHost)
                ? ""
                : string.Format(" --remote-host \"{0}\"", _activeRemoteHost);

            var psi = new ProcessStartInfo(_pythonExe)
            {
                Arguments = string.Format(
                    "-B \"{0}\" --data-dir \"{1}\" serve --host 127.0.0.1 --port {2} --migrate{3}",
                    _serverScript, _dataDir, _port, extraArgs),
                UseShellExecute = false,
                CreateNoWindow = true,
                WorkingDirectory = Path.GetDirectoryName(_serverScript)
            };
            psi.EnvironmentVariables["PYTHONDONTWRITEBYTECODE"] = "1";
            psi.EnvironmentVariables["PYTHONUTF8"] = "1";
            psi.EnvironmentVariables["DOCOPS_SHUTDOWN_TOKEN"] = _shutdownToken;

            _serverProc = Process.Start(psi);

            int healthCode = WaitForHealth(_port, 35000);
            if (healthCode == 200)
            {
                _tray.Text = string.Format("DocOps QA — http://127.0.0.1:{0}", _port);
                if (openBrowser)
                {
                    OpenAppWindow();
                    _tray.ShowBalloonTip(
                        3500,
                        "DocOps QA is ready",
                        "Opened in a standalone window. DocOps stays running in the system tray.",
                        ToolTipIcon.Info);
                }
            }
            else if (healthCode == 503)
            {
                _tray.Text = string.Format("DocOps QA — DB Setup Needed (:{0})", _port);
                var ask = MessageBox.Show(
                    "DocOps QA started, but PostgreSQL is not connected yet.\nWould you like to configure or auto-setup your PostgreSQL connection now?",
                    "DocOps QA — PostgreSQL Connection",
                    MessageBoxButtons.YesNo,
                    MessageBoxIcon.Warning);
                if (ask == DialogResult.Yes)
                {
                    OpenPostgresDialog();
                }
                else if (openBrowser)
                {
                    OpenAppWindow();
                }
            }
            else
            {
                MessageBox.Show(
                    "DocOps QA did not respond on http://127.0.0.1:" + _port + ".\nCheck the logs inside:\n" + Path.Combine(_dataDir, "logs"),
                    "DocOps QA — Startup Issue",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Error);
            }
        }

        private int WaitForHealth(int port, int timeoutMs)
        {
            var sw = Stopwatch.StartNew();
            string url = string.Format("http://127.0.0.1:{0}/healthz/", port);
            while (sw.ElapsedMilliseconds < timeoutMs)
            {
                if (_serverProc == null || _serverProc.HasExited)
                {
                    return 0;
                }
                try
                {
                    var req = (HttpWebRequest)WebRequest.Create(url);
                    req.Timeout = 1200;
                    using (var resp = (HttpWebResponse)req.GetResponse())
                    {
                        return (int)resp.StatusCode;
                    }
                }
                catch (WebException ex)
                {
                    var resp = ex.Response as HttpWebResponse;
                    if (resp != null)
                    {
                        return (int)resp.StatusCode;
                    }
                }
                catch { }
                Thread.Sleep(300);
            }
            return 0;
        }

        private static string FindAppWindowBrowser()
        {
            string[] candidates = new[]
            {
                Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFilesX86), "Microsoft", "Edge", "Application", "msedge.exe"),
                Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "Microsoft", "Edge", "Application", "msedge.exe"),
                Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "Google", "Chrome", "Application", "chrome.exe"),
                Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFilesX86), "Google", "Chrome", "Application", "chrome.exe"),
                Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Google", "Chrome", "Application", "chrome.exe")
            };
            foreach (string path in candidates)
            {
                if (File.Exists(path)) { return path; }
            }
            return null;
        }

        private void OpenAppWindow()
        {
            if (_port <= 0) { return; }
            string url = string.Format("http://127.0.0.1:{0}/", _port);
            string browser = FindAppWindowBrowser();
            if (!string.IsNullOrEmpty(browser))
            {
                var psi = new ProcessStartInfo(browser)
                {
                    Arguments = string.Format("--new-window \"--app={0}\"", url),
                    UseShellExecute = false
                };
                Process.Start(psi);
                return;
            }
            Process.Start(new ProcessStartInfo(url) { UseShellExecute = true });
        }

        private void RestartServer(bool openBrowser)
        {
            StartServerAndOpen(openBrowser);
        }

        private static string NewRandomPin()
        {
            var bytes = new byte[4];
            using (var rng = RandomNumberGenerator.Create())
            {
                rng.GetBytes(bytes);
            }
            uint value = BitConverter.ToUInt32(bytes, 0) % 1000000u;
            return value.ToString("D6");
        }

        private bool PostRemoteControl(bool enabled, string host, string pin)
        {
            if (_port <= 0 || string.IsNullOrEmpty(_shutdownToken)) { return false; }
            try
            {
                var payload = new Dictionary<string, object>
                {
                    { "enabled", enabled },
                    { "host", host ?? "" },
                    { "pin", pin ?? "" }
                };
                byte[] body = Encoding.UTF8.GetBytes(_json.Serialize(payload));
                var req = (HttpWebRequest)WebRequest.Create(string.Format("http://127.0.0.1:{0}/__docops_remote", _port));
                req.Method = "POST";
                req.ContentType = "application/json";
                req.Timeout = 4000;
                req.Headers["X-DocOps-Shutdown-Token"] = _shutdownToken;
                req.ContentLength = body.Length;
                using (var stream = req.GetRequestStream())
                {
                    stream.Write(body, 0, body.Length);
                }
                using (var resp = (HttpWebResponse)req.GetResponse())
                {
                    return (int)resp.StatusCode == 200;
                }
            }
            catch
            {
                return false;
            }
        }

        private static bool WaitForPublicTunnelReady(string url, int timeoutMs)
        {
            var sw = Stopwatch.StartNew();
            // Wait briefly before the first lookup so Windows does not cache NXDOMAIN (TTL 60s).
            Thread.Sleep(6000);
            string probe = url.TrimEnd('/') + "/healthz/";
            while (sw.ElapsedMilliseconds < timeoutMs)
            {
                try
                {
                    var req = (HttpWebRequest)WebRequest.Create(probe);
                    req.Timeout = 3500;
                    req.AllowAutoRedirect = false;
                    using (var resp = (HttpWebResponse)req.GetResponse())
                    {
                        int code = (int)resp.StatusCode;
                        if (code >= 200 && code < 500) { return true; }
                    }
                }
                catch (WebException ex)
                {
                    var resp = ex.Response as HttpWebResponse;
                    if (resp != null && (int)resp.StatusCode < 500) { return true; }
                }
                catch { }
                Thread.Sleep(2000);
            }
            return false;
        }

        private string EnsureCloudflaredInstalled(string existingPath)
        {
            if (!string.IsNullOrEmpty(existingPath) && File.Exists(existingPath))
            {
                return existingPath;
            }
            string targetDir = Path.Combine(_dataDir, "tools");
            string targetExe = Path.Combine(targetDir, "cloudflared.exe");
            if (File.Exists(targetExe))
            {
                return targetExe;
            }
            var ask = MessageBox.Show(
                "cloudflared.exe is needed for Cloudflare Tunnel remote access.\n"
                + "Download the official signed cloudflared.exe from Cloudflare GitHub Releases into:\n"
                + targetExe + "?",
                "DocOps QA — Download cloudflared",
                MessageBoxButtons.YesNo,
                MessageBoxIcon.Question);
            if (ask != DialogResult.Yes) { return ""; }

            Directory.CreateDirectory(targetDir);
            string tempFile = targetExe + ".downloading";
            try
            {
                using (var client = new WebClient())
                {
                    client.Headers["User-Agent"] = "DocOps-QA-Portable";
                    client.DownloadFile(
                        "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe",
                        tempFile);
                }
                var verifyPsi = new ProcessStartInfo("powershell.exe")
                {
                    Arguments = string.Format(
                        "-NoProfile -NonInteractive -Command \"$s = Get-AuthenticodeSignature -LiteralPath '{0}'; if ($s.Status -eq 'Valid' -and $s.SignerCertificate.Subject -match 'Cloudflare') {{ exit 0 }} else {{ exit 1 }}\"",
                        tempFile.Replace("'", "''")),
                    UseShellExecute = false,
                    CreateNoWindow = true
                };
                using (var vp = Process.Start(verifyPsi))
                {
                    vp.WaitForExit(15000);
                    if (vp.ExitCode != 0)
                    {
                        try { File.Delete(tempFile); } catch { }
                        MessageBox.Show("Downloaded cloudflared.exe failed Cloudflare Authenticode signature verification.", "DocOps QA — Security", MessageBoxButtons.OK, MessageBoxIcon.Error);
                        return "";
                    }
                }
                if (File.Exists(targetExe)) { File.Delete(targetExe); }
                File.Move(tempFile, targetExe);
                return targetExe;
            }
            catch (Exception ex)
            {
                try { File.Delete(tempFile); } catch { }
                MessageBox.Show("Could not download cloudflared.exe:\n" + ex.Message, "DocOps QA", MessageBoxButtons.OK, MessageBoxIcon.Error);
                return "";
            }
        }

        private void StopTunnel()
        {
            _activeRemoteUrl = "";
            _activeRemoteHost = "";
            _activeRemotePin = "";
            PostRemoteControl(false, "", "");
            if (_tunnelProc != null)
            {
                try
                {
                    if (!_tunnelProc.HasExited)
                    {
                        _tunnelProc.Kill();
                        _tunnelProc.WaitForExit(3000);
                    }
                }
                catch { }
                finally
                {
                    _tunnelProc.Dispose();
                    _tunnelProc = null;
                }
            }
        }

        private void StopServer()
        {
            if (_serverProc == null) { return; }
            try
            {
                if (!_serverProc.HasExited && _port > 0 && !string.IsNullOrEmpty(_shutdownToken))
                {
                    try
                    {
                        var req = (HttpWebRequest)WebRequest.Create(string.Format("http://127.0.0.1:{0}/__docops_shutdown", _port));
                        req.Method = "POST";
                        req.Timeout = 2000;
                        req.ContentLength = 0;
                        req.Headers["X-DocOps-Shutdown-Token"] = _shutdownToken;
                        using (req.GetResponse()) { }
                    }
                    catch { }
                    if (!_serverProc.WaitForExit(4000))
                    {
                        _serverProc.Kill();
                        _serverProc.WaitForExit(2000);
                    }
                }
            }
            catch { }
            finally
            {
                _serverProc.Dispose();
                _serverProc = null;
            }
        }

        private void ShowDiagnostics()
        {
            var res = Program.RunPythonCommand(_pythonExe, _serverScript, _dataDir, "doctor", null, 12000);
            string text = string.IsNullOrEmpty(res.StdOut) ? res.StdErr : res.StdOut;
            using (var dlg = new Form
            {
                Text = "DocOps QA — System Diagnostics",
                Width = 620,
                Height = 460,
                StartPosition = FormStartPosition.CenterScreen
            })
            {
                var box = new TextBox
                {
                    Multiline = true,
                    ReadOnly = true,
                    ScrollBars = ScrollBars.Both,
                    Dock = DockStyle.Fill,
                    Font = new Font("Consolas", 9.5f),
                    Text = text
                };
                dlg.Controls.Add(box);
                dlg.ShowDialog();
            }
        }

        private void OpenPostgresDialog()
        {
            using (var dlg = new PostgresProfileForm(_pythonExe, _serverScript, _dataDir))
            {
                if (dlg.ShowDialog() == DialogResult.OK && dlg.ProfileChanged)
                {
                    RestartServer(true);
                }
            }
        }

        private void OpenCloudflareDialog()
        {
            using (var dlg = new CloudflareDialog(_pythonExe, _serverScript, _dataDir, _activeRemoteUrl, _activeRemotePin))
            {
                var res = dlg.ShowDialog();
                if (res == DialogResult.Yes)
                {
                    StartCloudflareTunnel(dlg.SelectedMode, dlg.SelectedHostname, dlg.SelectedToken, dlg.CloudflaredPath);
                }
                else if (res == DialogResult.Abort)
                {
                    StopTunnel();
                    MessageBox.Show("Cloudflare Tunnel stopped. All remote sessions are revoked and DocOps is local-only.", "DocOps QA", MessageBoxButtons.OK, MessageBoxIcon.Information);
                }
            }
        }

        private void StartCloudflareTunnel(string mode, string hostname, string token, string cloudflaredExe)
        {
            StopTunnel();
            cloudflaredExe = EnsureCloudflaredInstalled(cloudflaredExe);
            if (string.IsNullOrEmpty(cloudflaredExe) || !File.Exists(cloudflaredExe))
            {
                return;
            }

            if (mode == "named")
            {
                if (string.IsNullOrEmpty(hostname) || string.IsNullOrEmpty(token))
                {
                    MessageBox.Show("Named tunnel requires both a hostname and a Cloudflare Tunnel token.", "DocOps QA", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                    return;
                }
                _activeRemoteHost = hostname;
                _activeRemoteUrl = "https://" + hostname;
                _activeRemotePin = "";
                PostRemoteControl(true, _activeRemoteHost, "");

                var psi = new ProcessStartInfo(cloudflaredExe)
                {
                    Arguments = "tunnel --no-autoupdate run",
                    UseShellExecute = false,
                    CreateNoWindow = true,
                    RedirectStandardError = true
                };
                psi.EnvironmentVariables["TUNNEL_TOKEN"] = token;
                _tunnelProc = Process.Start(psi);
                _tunnelProc.ErrorDataReceived += delegate { };
                _tunnelProc.BeginErrorReadLine();
                MessageBox.Show("Cloudflare Named Tunnel started for:\n" + _activeRemoteUrl, "DocOps QA — Remote Access Active", MessageBoxButtons.OK, MessageBoxIcon.Information);
                return;
            }

            // Quick Tunnel (1-click, random URL + random 6-digit PIN, async stderr drain, HTTP/2, readiness wait)
            string foundUrl = "";
            bool tunnelRegistered = false;
            var tunnelReady = new ManualResetEventSlim(false);
            var regex = new Regex(@"https://[a-z0-9-]+\.trycloudflare\.com", RegexOptions.IgnoreCase);

            var quickPsi = new ProcessStartInfo(cloudflaredExe)
            {
                Arguments = string.Format("tunnel --no-autoupdate --protocol http2 --url http://127.0.0.1:{0}", _port),
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardError = true
            };
            _tunnelProc = Process.Start(quickPsi);
            _tunnelProc.ErrorDataReceived += delegate(object s, DataReceivedEventArgs e)
            {
                if (e.Data == null) { return; }
                if (string.IsNullOrEmpty(foundUrl))
                {
                    var m = regex.Match(e.Data);
                    if (m.Success) { foundUrl = m.Value; }
                }
                if (!tunnelRegistered && e.Data.IndexOf("Registered tunnel connection", StringComparison.OrdinalIgnoreCase) >= 0)
                {
                    tunnelRegistered = true;
                }
                if (!string.IsNullOrEmpty(foundUrl) && tunnelRegistered)
                {
                    tunnelReady.Set();
                }
            };
            _tunnelProc.BeginErrorReadLine();

            if (!tunnelReady.Wait(22000) || string.IsNullOrEmpty(foundUrl))
            {
                StopTunnel();
                MessageBox.Show("Could not establish Cloudflare Quick Tunnel. Check your Internet connection.", "DocOps QA", MessageBoxButtons.OK, MessageBoxIcon.Error);
                return;
            }

            string pin = NewRandomPin();
            string remoteHost = new Uri(foundUrl).Host;
            if (!PostRemoteControl(true, remoteHost, pin))
            {
                StopTunnel();
                MessageBox.Show("Could not register remote tunnel host on local DocOps server.", "DocOps QA", MessageBoxButtons.OK, MessageBoxIcon.Error);
                return;
            }

            _activeRemoteUrl = foundUrl;
            _activeRemoteHost = remoteHost;
            _activeRemotePin = pin;

            // Wait for DNS propagation & Cloudflare edge route before showing the URL so it opens immediately
            WaitForPublicTunnelReady(foundUrl, 25000);

            try { Clipboard.SetText(string.Format("URL: {0}\r\nPIN: {1}", foundUrl, pin)); } catch { }
            MessageBox.Show(
                string.Format(
                    "Remote access is ready (copied to clipboard):\n\nURL: {0}\nTemporary 6-digit PIN: {1}\n\nBoth this PIN and your DocOps account login are required. PostgreSQL is never exposed.",
                    foundUrl, pin),
                "DocOps QA — Remote Access Active",
                MessageBoxButtons.OK,
                MessageBoxIcon.Information);
        }

        private void ExitCleanly()
        {
            StopTunnel();
            StopServer();
            try
            {
                Program.RunPythonCommand(_pythonExe, _serverScript, _dataDir, "stop-managed-db", null, 15000);
            }
            catch { }
            _tray.Visible = false;
            _tray.Dispose();
            ExitThread();
        }
    }

    internal sealed class PostgresProfileForm : Form
    {
        private readonly string _pythonExe;
        private readonly string _serverScript;
        private readonly string _dataDir;
        private readonly JavaScriptSerializer _json = new JavaScriptSerializer();

        private readonly TextBox _nameBox = new TextBox { Left = 130, Top = 18, Width = 310, Text = "Local PostgreSQL" };
        private readonly TextBox _hostBox = new TextBox { Left = 130, Top = 50, Width = 310, Text = "127.0.0.1" };
        private readonly TextBox _portBox = new TextBox { Left = 130, Top = 82, Width = 120, Text = "5432" };
        private readonly TextBox _dbBox = new TextBox { Left = 130, Top = 114, Width = 310, Text = "docops_qa" };
        private readonly TextBox _userBox = new TextBox { Left = 130, Top = 146, Width = 310, Text = "docops_qa" };
        private readonly TextBox _passBox = new TextBox { Left = 130, Top = 178, Width = 310, UseSystemPasswordChar = true };
        private readonly ComboBox _sslBox = new ComboBox { Left = 130, Top = 210, Width = 180, DropDownStyle = ComboBoxStyle.DropDownList };
        private readonly Label _statusLabel = new Label { Left = 18, Top = 248, Width = 422, Height = 44 };

        public bool ProfileChanged { get; private set; }

        public PostgresProfileForm(string pythonExe, string serverScript, string dataDir)
        {
            _pythonExe = pythonExe;
            _serverScript = serverScript;
            _dataDir = dataDir;

            Text = "DocOps QA — PostgreSQL Profile (DPAPI Protected)";
            FormBorderStyle = FormBorderStyle.FixedDialog;
            MaximizeBox = false;
            MinimizeBox = false;
            StartPosition = FormStartPosition.CenterScreen;
            ClientSize = new Size(460, 345);

            AddRow("Profile name:", _nameBox, 21);
            AddRow("Host:", _hostBox, 53);
            AddRow("Port:", _portBox, 85);
            AddRow("Database:", _dbBox, 117);
            AddRow("Username:", _userBox, 149);
            AddRow("Password:", _passBox, 181);

            _sslBox.Items.AddRange(new object[] { "prefer", "require", "verify-ca", "verify-full" });
            _sslBox.SelectedIndex = 0;
            AddRow("TLS / SSL mode:", _sslBox, 213);

            Controls.Add(_statusLabel);

            var testBtn = new Button { Left = 18, Top = 298, Width = 115, Height = 30, Text = "Test" };
            testBtn.Click += delegate { TestProfile(); };
            Controls.Add(testBtn);

            var autoBtn = new Button { Left = 138, Top = 298, Width = 115, Height = 30, Text = "Auto Local DB" };
            autoBtn.Click += delegate { AutoProvisionLocal(); };
            Controls.Add(autoBtn);

            var saveBtn = new Button { Left = 258, Top = 298, Width = 100, Height = 30, Text = "Save & Apply" };
            saveBtn.Click += delegate { SaveProfile(); };
            Controls.Add(saveBtn);

            var closeBtn = new Button { Left = 364, Top = 298, Width = 76, Height = 30, Text = "Close", DialogResult = DialogResult.Cancel };
            Controls.Add(closeBtn);
        }

        private void AutoProvisionLocal()
        {
            _statusLabel.Text = "Setting up isolated local PostgreSQL database...";
            Application.DoEvents();
            var res = Program.RunPythonCommand(_pythonExe, _serverScript, _dataDir, "provision-local-db", null, 45000);
            if (res.ExitCode == 0)
            {
                ProfileChanged = true;
                DialogResult = DialogResult.OK;
                Close();
            }
            else
            {
                try
                {
                    var data = _json.Deserialize<Dictionary<string, object>>(res.StdOut);
                    _statusLabel.Text = Convert.ToString(data["message"]);
                }
                catch
                {
                    _statusLabel.Text = string.IsNullOrEmpty(res.StdErr) ? "Auto-setup failed." : res.StdErr;
                }
            }
        }

        private void AddRow(string labelText, Control input, int top)
        {
            Controls.Add(new Label { Left = 18, Top = top, Width = 108, Text = labelText });
            Controls.Add(input);
        }

        private string SerializeInput()
        {
            var payload = new Dictionary<string, object>
            {
                { "name", _nameBox.Text.Trim() },
                { "host", _hostBox.Text.Trim() },
                { "port", _portBox.Text.Trim() },
                { "dbname", _dbBox.Text.Trim() },
                { "user", _userBox.Text.Trim() },
                { "password", _passBox.Text },
                { "sslmode", Convert.ToString(_sslBox.SelectedItem) }
            };
            return _json.Serialize(payload);
        }

        private void TestProfile()
        {
            _statusLabel.Text = "Testing PostgreSQL connection...";
            Application.DoEvents();
            var res = Program.RunPythonCommand(_pythonExe, _serverScript, _dataDir, "profile test", SerializeInput(), 10000);
            try
            {
                var data = _json.Deserialize<Dictionary<string, object>>(res.StdOut);
                _statusLabel.Text = Convert.ToString(data["message"]);
            }
            catch
            {
                _statusLabel.Text = string.IsNullOrEmpty(res.StdErr) ? "Connection test failed." : res.StdErr;
            }
        }

        private void SaveProfile()
        {
            var res = Program.RunPythonCommand(_pythonExe, _serverScript, _dataDir, "profile save", SerializeInput(), 10000);
            if (res.ExitCode == 0)
            {
                ProfileChanged = true;
                DialogResult = DialogResult.OK;
                Close();
            }
            else
            {
                _statusLabel.Text = string.IsNullOrEmpty(res.StdErr) ? "Could not save profile." : res.StdErr;
            }
        }
    }

    internal sealed class CloudflareDialog : Form
    {
        private readonly ComboBox _modeBox = new ComboBox { Left = 150, Top = 20, Width = 310, DropDownStyle = ComboBoxStyle.DropDownList };
        private readonly Label _hostLbl = new Label { Left = 18, Top = 57, Width = 128, Text = "Hostname:" };
        private readonly TextBox _hostBox = new TextBox { Left = 150, Top = 54, Width = 310 };
        private readonly Label _tokenLbl = new Label { Left = 18, Top = 91, Width = 128, Text = "Tunnel token:" };
        private readonly TextBox _tokenBox = new TextBox { Left = 150, Top = 88, Width = 310, UseSystemPasswordChar = true };

        public string SelectedMode { get { return _modeBox.SelectedIndex == 0 ? "quick" : "named"; } }
        public string SelectedHostname { get { return _hostBox.Text.Trim(); } }
        public string SelectedToken { get { return _tokenBox.Text.Trim(); } }
        public string CloudflaredPath { get; private set; }

        public CloudflareDialog(string pythonExe, string serverScript, string dataDir, string activeUrl, string activePin)
        {
            Text = "DocOps QA — Remote Access (Cloudflare Tunnel)";
            FormBorderStyle = FormBorderStyle.FixedDialog;
            MaximizeBox = false;
            MinimizeBox = false;
            StartPosition = FormStartPosition.CenterScreen;
            ClientSize = new Size(486, 265);

            var statusRes = Program.RunPythonCommand(pythonExe, serverScript, dataDir, "cloudflare status", null, 8000);
            try
            {
                var data = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(statusRes.StdOut);
                if (data != null)
                {
                    CloudflaredPath = data.ContainsKey("cloudflared_path") ? Convert.ToString(data["cloudflared_path"]) : "";
                    if (data.ContainsKey("hostname")) { _hostBox.Text = Convert.ToString(data["hostname"]); }
                }
            }
            catch { CloudflaredPath = ""; }

            _modeBox.Items.Add("Quick Tunnel (1-click HTTPS + random 6-digit PIN)");
            _modeBox.Items.Add("Named Tunnel (Cloudflare Access custom domain)");
            _modeBox.SelectedIndex = 0;

            Controls.Add(new Label { Left = 18, Top = 23, Width = 128, Text = "Tunnel mode:" });
            Controls.Add(_modeBox);
            Controls.Add(_hostLbl);
            Controls.Add(_hostBox);
            Controls.Add(_tokenLbl);
            Controls.Add(_tokenBox);

            Action syncVisibility = delegate
            {
                bool isNamed = _modeBox.SelectedIndex == 1;
                _hostLbl.Visible = isNamed;
                _hostBox.Visible = isNamed;
                _tokenLbl.Visible = isNamed;
                _tokenBox.Visible = isNamed;
            };
            _modeBox.SelectedIndexChanged += delegate { syncVisibility(); };
            syncVisibility();

            string statusText = string.IsNullOrEmpty(activeUrl)
                ? "Status: Disabled (local-only on 127.0.0.1).\nQuick Tunnel generates a random HTTPS URL + 6-digit PIN automatically. PostgreSQL is never exposed."
                : (string.IsNullOrEmpty(activePin)
                    ? "Active URL: " + activeUrl
                    : string.Format("Active URL: {0}\nTemporary 6-digit PIN: {1}", activeUrl, activePin));
            Controls.Add(new Label { Left = 18, Top = 128, Width = 446, Height = 58, Text = statusText });

            var startBtn = new Button { Left = 18, Top = 204, Width = 145, Height = 32, Text = "Start Tunnel", DialogResult = DialogResult.Yes };
            var stopBtn = new Button { Left = 172, Top = 204, Width = 135, Height = 32, Text = "Stop Tunnel", DialogResult = DialogResult.Abort, Enabled = !string.IsNullOrEmpty(activeUrl) };
            var closeBtn = new Button { Left = 370, Top = 204, Width = 90, Height = 32, Text = "Close", DialogResult = DialogResult.Cancel };
            Controls.Add(startBtn);
            Controls.Add(stopBtn);
            Controls.Add(closeBtn);
        }
    }
}
