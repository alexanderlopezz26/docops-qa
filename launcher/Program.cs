using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.Drawing.Text;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Win32;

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
            bool testMenu = false;
            string cliDataDir = "";
            string screenshotDir = "";
            string cliLang = "";

            for (int i = 0; i < args.Length; i++)
            {
                if (string.Equals(args[i], "--self-test", StringComparison.OrdinalIgnoreCase))
                {
                    selfTest = true;
                }
                else if (string.Equals(args[i], "--test-menu", StringComparison.OrdinalIgnoreCase))
                {
                    testMenu = true;
                }
                else if (string.Equals(args[i], "--screenshot-menu", StringComparison.OrdinalIgnoreCase) && i + 1 < args.Length)
                {
                    screenshotDir = args[++i];
                }
                else if (string.Equals(args[i], "--lang", StringComparison.OrdinalIgnoreCase) && i + 1 < args.Length)
                {
                    cliLang = args[++i];
                }
                else if (string.Equals(args[i], "--data-dir", StringComparison.OrdinalIgnoreCase) && i + 1 < args.Length)
                {
                    cliDataDir = args[++i];
                }
            }

            if (testMenu)
            {
                if (!string.IsNullOrWhiteSpace(cliLang))
                {
                    LauncherUiPrefs.Language = LauncherUiPrefs.NormalizeLanguage(cliLang);
                }
                return RunMenuStressTest(screenshotDir);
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
                    LauncherUiPrefs.DetectOsDefault();
                    MessageBox.Show(
                        LauncherUiPrefs.T(
                            "DocOps QA is already running. Check the system tray icon near the Windows clock.",
                            "DocOps QA ya está en ejecución. Revisa el icono de bandeja junto al reloj de Windows."),
                        "DocOps QA",
                        MessageBoxButtons.OK,
                        MessageBoxIcon.Information);
                    return 0;
                }

                Application.EnableVisualStyles();
                Application.SetCompatibleTextRenderingDefault(false);

                if (!File.Exists(pythonExe) || !File.Exists(serverScript))
                {
                    LauncherUiPrefs.DetectOsDefault();
                    MessageBox.Show(
                        LauncherUiPrefs.T(
                            "Portable runtime files are incomplete.\nExtract the entire DocOps-Portable-Windows-x64.zip archive before running DocOps.exe.",
                            "Los archivos del runtime portable están incompletos.\nExtrae el archivo DocOps-Portable-Windows-x64.zip completo antes de ejecutar DocOps.exe."),
                        LauncherUiPrefs.T("DocOps QA — Incomplete Package", "DocOps QA — Paquete incompleto"),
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

        private static int RunMenuStressTest(string screenshotDir)
        {
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);

            int invoked = 0;
            var entries = new List<ModernMenuEntry>
            {
                ModernMenuEntry.Action(LauncherUiPrefs.T("Open DocOps Window", "Abrir ventana de DocOps"), "\uE8A7", delegate { invoked++; }, true, false),
                ModernMenuEntry.Separator(),
                ModernMenuEntry.Action(LauncherUiPrefs.T("PostgreSQL Profiles...", "Perfiles de PostgreSQL..."), "\uE968", delegate { invoked++; }, false, false),
                ModernMenuEntry.Action(LauncherUiPrefs.T("Remote Access (Cloudflare Tunnel)...", "Acceso remoto (Cloudflare Tunnel)..."), "\uE774", delegate { invoked++; }, false, false),
                ModernMenuEntry.Action(LauncherUiPrefs.T("Language & Theme...", "Idioma y tema..."), "\uE775", delegate { invoked++; }, false, false),
                ModernMenuEntry.Action(LauncherUiPrefs.T("System Diagnostics", "Diagnóstico del sistema"), "\uE9D9", delegate { invoked++; }, false, false),
                ModernMenuEntry.Separator(),
                ModernMenuEntry.Action(LauncherUiPrefs.T("Open Data Folder", "Abrir carpeta de datos"), "\uE8B7", delegate { invoked++; }, false, false),
                ModernMenuEntry.Action(LauncherUiPrefs.T("Restart DocOps Service", "Reiniciar servicio DocOps"), "\uE72C", delegate { invoked++; }, false, false),
                ModernMenuEntry.Separator(),
                ModernMenuEntry.Action(LauncherUiPrefs.T("Stop DocOps and Exit", "Detener DocOps y salir"), "\uE7E8", delegate { invoked++; }, false, true)
            };

            using (var menu = new ModernTrayMenu(entries))
            {
                Rectangle wa = Screen.PrimaryScreen.WorkingArea;
                Point[] anchors = new[]
                {
                    new Point(wa.Right - 40, wa.Bottom - 5),
                    new Point(wa.Left + 10, wa.Top + 10),
                    new Point(wa.Left + 10, wa.Bottom - 5),
                    new Point(wa.Right - 10, wa.Top + 10),
                    new Point(wa.Left + wa.Width / 2, wa.Bottom - 2)
                };

                for (int cycle = 0; cycle < 35; cycle++)
                {
                    bool dark = (cycle % 2 == 0);
                    Point anchor = anchors[cycle % anchors.Length];
                    menu.ApplyThemeOverride(dark);
                    menu.ShowAt(anchor);
                    Application.DoEvents();

                    if (!menu.Visible) { return 11; }
                    if (menu.Left < wa.Left || menu.Top < wa.Top || menu.Right > wa.Right || menu.Bottom > wa.Bottom)
                    {
                        return 12;
                    }

                    if (!string.IsNullOrEmpty(screenshotDir) && cycle < 2)
                    {
                        Directory.CreateDirectory(screenshotDir);
                        string suffix = LauncherUiPrefs.Language;
                        string file = Path.Combine(screenshotDir, (dark ? "tray-menu-dark-" : "tray-menu-light-") + suffix + ".png");
                        menu.SaveRenderToFile(file);
                    }

                    if (cycle % 3 == 0)
                    {
                        menu.SimulateEscape();
                    }
                    else
                    {
                        menu.Hide();
                    }
                    Application.DoEvents();
                    if (menu.Visible) { return 13; }
                }
            }
            return 0;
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
                LauncherUiPrefs.Language = form.SelectedLanguage;
                LauncherUiPrefs.Save(chosen);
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

    internal static class AppIconLoader
    {
        public static Icon Load()
        {
            try
            {
                string exePath = Application.ExecutablePath;
                if (!string.IsNullOrEmpty(exePath) && File.Exists(exePath))
                {
                    Icon icon = Icon.ExtractAssociatedIcon(exePath);
                    if (icon != null)
                    {
                        return icon;
                    }
                }
            }
            catch { }
            return SystemIcons.Application;
        }
    }

    internal static class LauncherUiPrefs
    {
        public static string Language = "en";
        public static string Theme = "system";

        public static void DetectOsDefault()
        {
            try
            {
                string iso = System.Globalization.CultureInfo.CurrentUICulture.TwoLetterISOLanguageName;
                Language = string.Equals(iso, "es", StringComparison.OrdinalIgnoreCase) ? "es" : "en";
            }
            catch { Language = "en"; }
        }

        public static string NormalizeLanguage(string value)
        {
            return string.Equals((value ?? "").Trim(), "es", StringComparison.OrdinalIgnoreCase) ? "es" : "en";
        }

        public static string NormalizeTheme(string value)
        {
            string v = (value ?? "").Trim().ToLowerInvariant();
            if (v == "light" || v == "dark") { return v; }
            return "system";
        }

        public static string T(string en, string es)
        {
            return string.Equals(Language, "es", StringComparison.OrdinalIgnoreCase) ? es : en;
        }

        public static bool? ThemeOverride()
        {
            if (Theme == "dark") { return true; }
            if (Theme == "light") { return false; }
            return null;
        }

        public static void Load(string dataDir)
        {
            try
            {
                string path = Path.Combine(dataDir, "config", "ui-preferences.json");
                if (!File.Exists(path))
                {
                    DetectOsDefault();
                    return;
                }
                var ser = new JavaScriptSerializer();
                var map = ser.Deserialize<Dictionary<string, object>>(File.ReadAllText(path, Encoding.UTF8));
                if (map == null) { return; }
                if (map.ContainsKey("language")) { Language = NormalizeLanguage(Convert.ToString(map["language"])); }
                if (map.ContainsKey("theme")) { Theme = NormalizeTheme(Convert.ToString(map["theme"])); }
            }
            catch { }
        }

        public static void Save(string dataDir)
        {
            try
            {
                string cfgDir = Path.Combine(dataDir, "config");
                Directory.CreateDirectory(cfgDir);
                string path = Path.Combine(cfgDir, "ui-preferences.json");
                string tmp = path + ".tmp";
                var ser = new JavaScriptSerializer();
                var map = new Dictionary<string, string>
                {
                    { "language", NormalizeLanguage(Language) },
                    { "theme", NormalizeTheme(Theme) }
                };
                File.WriteAllText(tmp, ser.Serialize(map), Encoding.UTF8);
                if (File.Exists(path)) { File.Delete(path); }
                File.Move(tmp, path);
            }
            catch { }
        }
    }

    internal sealed class PreferencesDialog : Form
    {
        private readonly ComboBox _langCombo = new ComboBox { DropDownStyle = ComboBoxStyle.DropDownList, Left = 140, Top = 18, Width = 200 };
        private readonly ComboBox _themeCombo = new ComboBox { DropDownStyle = ComboBoxStyle.DropDownList, Left = 140, Top = 56, Width = 200 };
        private readonly Label _langLabel = new Label { Left = 18, Top = 22, Width = 115 };
        private readonly Label _themeLabel = new Label { Left = 18, Top = 60, Width = 115 };
        private readonly Button _okBtn = new Button { Left = 148, Top = 104, Width = 92, Height = 30, DialogResult = DialogResult.OK };
        private readonly Button _cancelBtn = new Button { Left = 248, Top = 104, Width = 92, Height = 30, DialogResult = DialogResult.Cancel };

        public string SelectedLanguage { get { return _langCombo.SelectedIndex == 1 ? "es" : "en"; } }
        public string SelectedTheme { get { return _themeCombo.SelectedIndex == 1 ? "light" : (_themeCombo.SelectedIndex == 2 ? "dark" : "system"); } }

        public PreferencesDialog(string lang, string theme)
        {
            Icon = AppIconLoader.Load();
            FormBorderStyle = FormBorderStyle.FixedDialog;
            MaximizeBox = false;
            MinimizeBox = false;
            StartPosition = FormStartPosition.CenterScreen;
            AutoScaleMode = AutoScaleMode.Dpi;
            ClientSize = new Size(362, 152);

            _langCombo.Items.AddRange(new object[] { "English", "Español" });
            _langCombo.SelectedIndex = string.Equals(lang, "es", StringComparison.OrdinalIgnoreCase) ? 1 : 0;

            int themeIdx = theme == "light" ? 1 : (theme == "dark" ? 2 : 0);
            RebuildThemeItems(_langCombo.SelectedIndex == 1, themeIdx);

            Controls.Add(_langLabel);
            Controls.Add(_langCombo);
            Controls.Add(_themeLabel);
            Controls.Add(_themeCombo);
            Controls.Add(_okBtn);
            Controls.Add(_cancelBtn);
            AcceptButton = _okBtn;
            CancelButton = _cancelBtn;

            _langCombo.SelectedIndexChanged += delegate
            {
                bool isEs = _langCombo.SelectedIndex == 1;
                int idx = Math.Max(0, _themeCombo.SelectedIndex);
                RebuildThemeItems(isEs, idx);
                ApplyLabels(isEs);
            };
            ApplyLabels(_langCombo.SelectedIndex == 1);
        }

        private void RebuildThemeItems(bool isEs, int selectedIndex)
        {
            _themeCombo.Items.Clear();
            _themeCombo.Items.AddRange(isEs
                ? new object[] { "Sistema", "Claro", "Oscuro" }
                : new object[] { "System", "Light", "Dark" });
            _themeCombo.SelectedIndex = Math.Max(0, Math.Min(2, selectedIndex));
        }

        private void ApplyLabels(bool isEs)
        {
            Text = isEs ? "DocOps QA — Idioma y tema" : "DocOps QA — Language & Theme";
            _langLabel.Text = isEs ? "Idioma:" : "Language:";
            _themeLabel.Text = isEs ? "Tema:" : "Theme:";
            _okBtn.Text = isEs ? "Guardar" : "Save";
            _cancelBtn.Text = isEs ? "Cancelar" : "Cancel";
        }
    }

    internal sealed class FirstRunForm : Form
    {
        private readonly TextBox _pathBox;
        private readonly ComboBox _langCombo = new ComboBox { DropDownStyle = ComboBoxStyle.DropDownList, Left = 362, Top = 14, Width = 140 };
        public string SelectedPath { get { return _pathBox.Text.Trim(); } }
        public string SelectedLanguage { get { return _langCombo.SelectedIndex == 1 ? "es" : "en"; } }

        public FirstRunForm(string defaultPath)
        {
            Icon = AppIconLoader.Load();
            FormBorderStyle = FormBorderStyle.FixedDialog;
            MaximizeBox = false;
            MinimizeBox = false;
            StartPosition = FormStartPosition.CenterScreen;
            AutoScaleMode = AutoScaleMode.Dpi;
            ClientSize = new Size(520, 224);

            _langCombo.Items.AddRange(new object[] { "English", "Español" });
            _langCombo.SelectedIndex = string.Equals(LauncherUiPrefs.Language, "es", StringComparison.OrdinalIgnoreCase) ? 1 : 0;
            Controls.Add(_langCombo);

            var intro = new Label { Left = 18, Top = 46, Width = 484, Height = 58 };
            Controls.Add(intro);

            _pathBox = new TextBox { Left = 18, Top = 112, Width = 385, Text = defaultPath };
            Controls.Add(_pathBox);

            var browseBtn = new Button { Left = 412, Top = 110, Width = 90, Height = 28 };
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

            var okBtn = new Button { Left = 280, Top = 166, Width = 116, Height = 32, DialogResult = DialogResult.OK };
            var cancelBtn = new Button { Left = 404, Top = 166, Width = 98, Height = 32, DialogResult = DialogResult.Cancel };
            Controls.Add(okBtn);
            Controls.Add(cancelBtn);
            AcceptButton = okBtn;
            CancelButton = cancelBtn;

            Action applyLang = delegate
            {
                bool isEs = _langCombo.SelectedIndex == 1;
                Text = isEs ? "DocOps QA — Carpeta de datos" : "DocOps QA — Data Location";
                intro.Text = isEs
                    ? "Elige dónde conservará DocOps QA los perfiles cifrados, registros y configuración local.\nMantener los datos en una carpeta dedicada protege tus ajustes al actualizar el portable."
                    : "Choose where DocOps QA stores encrypted connection profiles, logs, and local configuration.\nKeeping data in a dedicated folder ensures future portable updates preserve your settings.";
                browseBtn.Text = isEs ? "Examinar..." : "Browse...";
                okBtn.Text = isEs ? "Iniciar DocOps" : "Start DocOps";
                cancelBtn.Text = isEs ? "Cancelar" : "Cancel";
            };
            _langCombo.SelectedIndexChanged += delegate { applyLang(); };
            applyLang();
        }
    }

    internal sealed class LauncherContext : ApplicationContext
    {
        private readonly string _portableRoot;
        private readonly string _pythonExe;
        private readonly string _serverScript;
        private readonly string _dataDir;
        private readonly NotifyIcon _tray;
        private readonly ModernTrayMenu _trayMenu;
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

            LauncherUiPrefs.Load(_dataDir);
            _trayMenu = new ModernTrayMenu(BuildMenuEntries());
            _trayMenu.ApplyThemeOverride(LauncherUiPrefs.ThemeOverride());

            _tray = new NotifyIcon
            {
                Icon = AppIconLoader.Load(),
                Text = LauncherUiPrefs.T("DocOps QA (Portable)", "DocOps QA (Portátil)"),
                Visible = true
            };
            _tray.MouseUp += delegate(object sender, MouseEventArgs e)
            {
                if (e.Button == MouseButtons.Right)
                {
                    if (_trayMenu.Visible)
                    {
                        _trayMenu.Hide();
                    }
                    else
                    {
                        LauncherUiPrefs.Load(_dataDir);
                        _trayMenu.SetEntries(BuildMenuEntries());
                        _trayMenu.ApplyThemeOverride(LauncherUiPrefs.ThemeOverride());
                        _tray.Text = LauncherUiPrefs.T("DocOps QA (Portable)", "DocOps QA (Portátil)");
                        _trayMenu.ShowAt(Cursor.Position);
                    }
                }
            };
            _tray.DoubleClick += delegate { OpenAppWindow(); };

            StartServerAndOpen(true);
        }

        private List<ModernMenuEntry> BuildMenuEntries()
        {
            return new List<ModernMenuEntry>
            {
                ModernMenuEntry.Action(LauncherUiPrefs.T("Open DocOps Window", "Abrir ventana de DocOps"), "\uE8A7", delegate { OpenAppWindow(); }, true, false),
                ModernMenuEntry.Separator(),
                ModernMenuEntry.Action(LauncherUiPrefs.T("PostgreSQL Profiles...", "Perfiles de PostgreSQL..."), "\uE968", delegate { OpenPostgresDialog(); }, false, false),
                ModernMenuEntry.Action(LauncherUiPrefs.T("Remote Access (Cloudflare Tunnel)...", "Acceso remoto (Cloudflare Tunnel)..."), "\uE774", delegate { OpenCloudflareDialog(); }, false, false),
                ModernMenuEntry.Action(LauncherUiPrefs.T("Language & Theme...", "Idioma y tema..."), "\uE775", delegate { OpenPreferencesDialog(); }, false, false),
                ModernMenuEntry.Action(LauncherUiPrefs.T("System Diagnostics", "Diagnóstico del sistema"), "\uE9D9", delegate { ShowDiagnostics(); }, false, false),
                ModernMenuEntry.Separator(),
                ModernMenuEntry.Action(LauncherUiPrefs.T("Open Data Folder", "Abrir carpeta de datos"), "\uE8B7", delegate { Process.Start("explorer.exe", _dataDir); }, false, false),
                ModernMenuEntry.Action(LauncherUiPrefs.T("Restart DocOps Service", "Reiniciar servicio DocOps"), "\uE72C", delegate { RestartServer(false); }, false, false),
                ModernMenuEntry.Separator(),
                ModernMenuEntry.Action(LauncherUiPrefs.T("Stop DocOps and Exit", "Detener DocOps y salir"), "\uE7E8", delegate { ExitCleanly(); }, false, true)
            };
        }

        private void OpenPreferencesDialog()
        {
            LauncherUiPrefs.Load(_dataDir);
            using (var dlg = new PreferencesDialog(LauncherUiPrefs.Language, LauncherUiPrefs.Theme))
            {
                if (dlg.ShowDialog() != DialogResult.OK) { return; }
                LauncherUiPrefs.Language = dlg.SelectedLanguage;
                LauncherUiPrefs.Theme = dlg.SelectedTheme;
                LauncherUiPrefs.Save(_dataDir);
                _trayMenu.SetEntries(BuildMenuEntries());
                _trayMenu.ApplyThemeOverride(LauncherUiPrefs.ThemeOverride());
                _tray.Text = LauncherUiPrefs.T("DocOps QA (Portable)", "DocOps QA (Portátil)");
            }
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
            if ((healthCode == 200 || healthCode == 503) && !string.IsNullOrEmpty(_activeRemoteHost))
            {
                PostRemoteControl(true, _activeRemoteHost, _activeRemotePin);
            }
            if (healthCode == 200)
            {
                _tray.Text = string.Format("DocOps QA — http://127.0.0.1:{0}", _port);
                if (openBrowser)
                {
                    OpenAppWindow();
                    _tray.ShowBalloonTip(
                        3500,
                        LauncherUiPrefs.T("DocOps QA is ready", "DocOps QA está listo"),
                        LauncherUiPrefs.T(
                            "Opened in a standalone window. DocOps stays running in the system tray.",
                            "Abierto en una ventana independiente. DocOps sigue ejecutándose en la bandeja del sistema."),
                        ToolTipIcon.Info);
                }
            }
            else if (healthCode == 503)
            {
                _tray.Text = string.Format(LauncherUiPrefs.T("DocOps QA — DB Setup Needed (:{0})", "DocOps QA — Requiere configurar BD (:{0})"), _port);
                var ask = MessageBox.Show(
                    LauncherUiPrefs.T(
                        "DocOps QA started, but PostgreSQL is not connected yet.\nWould you like to configure or auto-setup your PostgreSQL connection now?",
                        "DocOps QA inició, pero PostgreSQL aún no está conectado.\n¿Deseas configurar o aprovisionar automáticamente tu conexión PostgreSQL ahora?"),
                    LauncherUiPrefs.T("DocOps QA — PostgreSQL Connection", "DocOps QA — Conexión PostgreSQL"),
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
                    LauncherUiPrefs.T(
                        "DocOps QA did not respond on http://127.0.0.1:" + _port + ".\nCheck the logs inside:\n" + Path.Combine(_dataDir, "logs"),
                        "DocOps QA no respondió en http://127.0.0.1:" + _port + ".\nRevisa los registros dentro de:\n" + Path.Combine(_dataDir, "logs")),
                    LauncherUiPrefs.T("DocOps QA — Startup Issue", "DocOps QA — Problema de inicio"),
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
                LauncherUiPrefs.T(
                    "cloudflared.exe is needed for Cloudflare Tunnel remote access.\nDownload the official signed cloudflared.exe from Cloudflare GitHub Releases into:\n" + targetExe + "?",
                    "Se necesita cloudflared.exe para el acceso remoto por Cloudflare Tunnel.\n¿Descargar el ejecutable oficial firmado cloudflared.exe desde GitHub Releases de Cloudflare en:\n" + targetExe + "?"),
                LauncherUiPrefs.T("DocOps QA — Download cloudflared", "DocOps QA — Descargar cloudflared"),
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
                verifyPsi.EnvironmentVariables.Remove("PSModulePath");
                using (var vp = Process.Start(verifyPsi))
                {
                    vp.WaitForExit(15000);
                    if (vp.ExitCode != 0)
                    {
                        try { File.Delete(tempFile); } catch { }
                        MessageBox.Show(
                            LauncherUiPrefs.T(
                                "Downloaded cloudflared.exe failed Cloudflare Authenticode signature verification.",
                                "El archivo cloudflared.exe descargado falló la verificación de firma Authenticode de Cloudflare."),
                            LauncherUiPrefs.T("DocOps QA — Security", "DocOps QA — Seguridad"),
                            MessageBoxButtons.OK,
                            MessageBoxIcon.Error);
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
                MessageBox.Show(
                    LauncherUiPrefs.T("Could not download cloudflared.exe:\n", "No se pudo descargar cloudflared.exe:\n") + ex.Message,
                    "DocOps QA",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Error);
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
            LauncherUiPrefs.Load(_dataDir);
            var res = Program.RunPythonCommand(_pythonExe, _serverScript, _dataDir, "doctor", null, 12000);
            string text = string.IsNullOrEmpty(res.StdOut) ? res.StdErr : res.StdOut;
            using (var dlg = new Form
            {
                Text = LauncherUiPrefs.T("DocOps QA — System Diagnostics", "DocOps QA — Diagnóstico del sistema"),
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
            LauncherUiPrefs.Load(_dataDir);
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
            LauncherUiPrefs.Load(_dataDir);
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
                    MessageBox.Show(
                        LauncherUiPrefs.T(
                            "Cloudflare Tunnel stopped. All remote sessions are revoked and DocOps is local-only.",
                            "Cloudflare Tunnel detenido. Todas las sesiones remotas fueron revocadas y DocOps es solo local."),
                        "DocOps QA",
                        MessageBoxButtons.OK,
                        MessageBoxIcon.Information);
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
                    MessageBox.Show(
                        LauncherUiPrefs.T(
                            "Named tunnel requires both a hostname and a Cloudflare Tunnel token.",
                            "Un túnel nombrado requiere un nombre de host y un token de Cloudflare Tunnel."),
                        "DocOps QA",
                        MessageBoxButtons.OK,
                        MessageBoxIcon.Warning);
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
                MessageBox.Show(
                    LauncherUiPrefs.T("Cloudflare Named Tunnel started for:\n", "Cloudflare Named Tunnel iniciado para:\n") + _activeRemoteUrl,
                    LauncherUiPrefs.T("DocOps QA — Remote Access Active", "DocOps QA — Acceso remoto activo"),
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Information);
                return;
            }

            // Quick Tunnel (1-click, random URL + random 6-digit PIN, async stderr drain, HTTP/2, readiness wait, 429 fast-fail)
            string foundUrl = "";
            bool tunnelRegistered = false;
            bool rateLimited429 = false;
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
                if (e.Data.IndexOf("status 429", StringComparison.OrdinalIgnoreCase) >= 0
                    || e.Data.IndexOf("429 Too Many Requests", StringComparison.OrdinalIgnoreCase) >= 0)
                {
                    rateLimited429 = true;
                    tunnelReady.Set();
                    return;
                }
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

            if (!tunnelReady.Wait(22000) || rateLimited429 || string.IsNullOrEmpty(foundUrl))
            {
                StopTunnel();
                MessageBox.Show(
                    rateLimited429
                        ? LauncherUiPrefs.T(
                            "Cloudflare Quick Tunnel rate-limited this IP (HTTP 429 Too Many Requests). Wait a few minutes or configure a Cloudflare Named Tunnel.",
                            "Cloudflare Quick Tunnel limitó temporalmente esta IP (HTTP 429 Too Many Requests). Espera unos minutos o configura un Cloudflare Named Tunnel.")
                        : LauncherUiPrefs.T(
                            "Could not establish Cloudflare Quick Tunnel. Check your Internet connection.",
                            "No se pudo establecer Cloudflare Quick Tunnel. Verifica tu conexión a Internet."),
                    "DocOps QA",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Error);
                return;
            }

            string pin = NewRandomPin();
            string remoteHost = new Uri(foundUrl).Host;
            if (!PostRemoteControl(true, remoteHost, pin))
            {
                StopTunnel();
                MessageBox.Show(
                    LauncherUiPrefs.T(
                        "Could not register remote tunnel host on local DocOps server.",
                        "No se pudo registrar el host remoto en el servidor local de DocOps."),
                    "DocOps QA",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Error);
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
                    LauncherUiPrefs.T(
                        "Remote access is ready (copied to clipboard):\n\nURL: {0}\nTemporary 6-digit PIN: {1}\n\nBoth this PIN and your DocOps account login are required. PostgreSQL is never exposed.",
                        "El acceso remoto está listo (copiado al portapapeles):\n\nURL: {0}\nPIN temporal de 6 dígitos: {1}\n\nSe requieren tanto este PIN como tu cuenta de DocOps. PostgreSQL nunca se expone."),
                    foundUrl, pin),
                LauncherUiPrefs.T("DocOps QA — Remote Access Active", "DocOps QA — Acceso remoto activo"),
                MessageBoxButtons.OK,
                MessageBoxIcon.Information);
        }

        private void ExitCleanly()
        {
            if (_trayMenu != null)
            {
                _trayMenu.Hide();
                _trayMenu.Dispose();
            }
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

            Text = LauncherUiPrefs.T("DocOps QA — PostgreSQL Profile (DPAPI Protected)", "DocOps QA — Perfil PostgreSQL (protegido con DPAPI)");
            FormBorderStyle = FormBorderStyle.FixedDialog;
            MaximizeBox = false;
            MinimizeBox = false;
            StartPosition = FormStartPosition.CenterScreen;
            ClientSize = new Size(476, 345);

            AddRow(LauncherUiPrefs.T("Profile name:", "Nombre del perfil:"), _nameBox, 21);
            AddRow(LauncherUiPrefs.T("Host:", "Servidor:"), _hostBox, 53);
            AddRow(LauncherUiPrefs.T("Port:", "Puerto:"), _portBox, 85);
            AddRow(LauncherUiPrefs.T("Database:", "Base de datos:"), _dbBox, 117);
            AddRow(LauncherUiPrefs.T("Username:", "Usuario:"), _userBox, 149);
            AddRow(LauncherUiPrefs.T("Password:", "Contraseña:"), _passBox, 181);

            _sslBox.Items.AddRange(new object[] { "prefer", "require", "verify-ca", "verify-full" });
            _sslBox.SelectedIndex = 0;
            AddRow(LauncherUiPrefs.T("TLS / SSL mode:", "Modo TLS / SSL:"), _sslBox, 213);

            Controls.Add(_statusLabel);

            var testBtn = new Button { Left = 18, Top = 298, Width = 100, Height = 30, Text = LauncherUiPrefs.T("Test", "Probar") };
            testBtn.Click += delegate { TestProfile(); };
            Controls.Add(testBtn);

            var autoBtn = new Button { Left = 124, Top = 298, Width = 124, Height = 30, Text = LauncherUiPrefs.T("Auto Local DB", "BD local auto") };
            autoBtn.Click += delegate { AutoProvisionLocal(); };
            Controls.Add(autoBtn);

            var saveBtn = new Button { Left = 254, Top = 298, Width = 120, Height = 30, Text = LauncherUiPrefs.T("Save & Apply", "Guardar y aplicar") };
            saveBtn.Click += delegate { SaveProfile(); };
            Controls.Add(saveBtn);

            var closeBtn = new Button { Left = 380, Top = 298, Width = 78, Height = 30, Text = LauncherUiPrefs.T("Close", "Cerrar"), DialogResult = DialogResult.Cancel };
            Controls.Add(closeBtn);
        }

        private void AutoProvisionLocal()
        {
            _statusLabel.Text = LauncherUiPrefs.T("Setting up isolated local PostgreSQL database...", "Configurando base de datos PostgreSQL local aislada...");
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
                    _statusLabel.Text = string.IsNullOrEmpty(res.StdErr) ? LauncherUiPrefs.T("Auto-setup failed.", "Falló la configuración automática.") : res.StdErr;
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
            _statusLabel.Text = LauncherUiPrefs.T("Testing PostgreSQL connection...", "Probando conexión con PostgreSQL...");
            Application.DoEvents();
            var res = Program.RunPythonCommand(_pythonExe, _serverScript, _dataDir, "profile test", SerializeInput(), 10000);
            try
            {
                var data = _json.Deserialize<Dictionary<string, object>>(res.StdOut);
                _statusLabel.Text = Convert.ToString(data["message"]);
            }
            catch
            {
                _statusLabel.Text = string.IsNullOrEmpty(res.StdErr) ? LauncherUiPrefs.T("Connection test failed.", "Falló la prueba de conexión.") : res.StdErr;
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
                _statusLabel.Text = string.IsNullOrEmpty(res.StdErr) ? LauncherUiPrefs.T("Could not save profile.", "No se pudo guardar el perfil.") : res.StdErr;
            }
        }
    }

    internal sealed class CloudflareDialog : Form
    {
        private readonly ComboBox _modeBox = new ComboBox { Left = 150, Top = 20, Width = 310, DropDownStyle = ComboBoxStyle.DropDownList };
        private readonly Label _hostLbl = new Label { Left = 18, Top = 57, Width = 128, Text = LauncherUiPrefs.T("Hostname:", "Nombre de host:") };
        private readonly TextBox _hostBox = new TextBox { Left = 150, Top = 54, Width = 310 };
        private readonly Label _tokenLbl = new Label { Left = 18, Top = 91, Width = 128, Text = LauncherUiPrefs.T("Tunnel token:", "Token del túnel:") };
        private readonly TextBox _tokenBox = new TextBox { Left = 150, Top = 88, Width = 310, UseSystemPasswordChar = true };

        public string SelectedMode { get { return _modeBox.SelectedIndex == 0 ? "quick" : "named"; } }
        public string SelectedHostname { get { return _hostBox.Text.Trim(); } }
        public string SelectedToken { get { return _tokenBox.Text.Trim(); } }
        public string CloudflaredPath { get; private set; }

        public CloudflareDialog(string pythonExe, string serverScript, string dataDir, string activeUrl, string activePin)
        {
            Text = LauncherUiPrefs.T("DocOps QA — Remote Access (Cloudflare Tunnel)", "DocOps QA — Acceso remoto (Cloudflare Tunnel)");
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

            _modeBox.Items.Add(LauncherUiPrefs.T("Quick Tunnel (1-click HTTPS + random 6-digit PIN)", "Túnel rápido (HTTPS en 1 clic + PIN de 6 dígitos)"));
            _modeBox.Items.Add(LauncherUiPrefs.T("Named Tunnel (Cloudflare Access custom domain)", "Túnel nombrado (dominio propio Cloudflare Access)"));
            _modeBox.SelectedIndex = 0;

            Controls.Add(new Label { Left = 18, Top = 23, Width = 128, Text = LauncherUiPrefs.T("Tunnel mode:", "Modo de túnel:") });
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
                ? LauncherUiPrefs.T(
                    "Status: Disabled (local-only on 127.0.0.1).\nQuick Tunnel generates a random HTTPS URL + 6-digit PIN automatically. PostgreSQL is never exposed.",
                    "Estado: Deshabilitado (solo local en 127.0.0.1).\nEl túnel rápido genera una URL HTTPS y un PIN de 6 dígitos automáticamente. PostgreSQL nunca se expone.")
                : (string.IsNullOrEmpty(activePin)
                    ? LauncherUiPrefs.T("Active URL: ", "URL activa: ") + activeUrl
                    : string.Format(LauncherUiPrefs.T("Active URL: {0}\nTemporary 6-digit PIN: {1}", "URL activa: {0}\nPIN temporal de 6 dígitos: {1}"), activeUrl, activePin));
            Controls.Add(new Label { Left = 18, Top = 128, Width = 446, Height = 58, Text = statusText });

            var startBtn = new Button { Left = 18, Top = 204, Width = 145, Height = 32, Text = LauncherUiPrefs.T("Start Tunnel", "Iniciar túnel"), DialogResult = DialogResult.Yes };
            var stopBtn = new Button { Left = 172, Top = 204, Width = 135, Height = 32, Text = LauncherUiPrefs.T("Stop Tunnel", "Detener túnel"), DialogResult = DialogResult.Abort, Enabled = !string.IsNullOrEmpty(activeUrl) };
            var closeBtn = new Button { Left = 370, Top = 204, Width = 90, Height = 32, Text = LauncherUiPrefs.T("Close", "Cerrar"), DialogResult = DialogResult.Cancel };
            Controls.Add(startBtn);
            Controls.Add(stopBtn);
            Controls.Add(closeBtn);
        }
    }

    internal sealed class ModernMenuEntry
    {
        public bool IsSeparator;
        public string Text;
        public string Glyph;
        public Action Callback;
        public bool IsPrimary;
        public bool IsDanger;

        public static ModernMenuEntry Separator()
        {
            return new ModernMenuEntry { IsSeparator = true };
        }

        public static ModernMenuEntry Action(string text, string glyph, Action callback, bool isPrimary, bool isDanger)
        {
            return new ModernMenuEntry
            {
                Text = text,
                Glyph = glyph,
                Callback = callback,
                IsPrimary = isPrimary,
                IsDanger = isDanger
            };
        }
    }

    internal sealed class ModernTrayMenu : Form
    {
        private const int CS_DROPSHADOW = 0x00020000;
        private const int DWMWA_WINDOW_CORNER_PREFERENCE = 33;
        private const int DWMWCP_ROUND = 2;

        [DllImport("user32.dll")]
        private static extern bool SetForegroundWindow(IntPtr hWnd);

        [DllImport("dwmapi.dll", PreserveSig = true)]
        private static extern int DwmSetWindowAttribute(IntPtr hwnd, int attr, ref int attrValue, int attrSize);

        private readonly List<ModernMenuEntry> _entries;
        private readonly List<Rectangle> _itemRects = new List<Rectangle>();
        private int _hoverIndex = -1;
        private bool _isDark = true;
        private bool? _themeOverride = null;

        private const int OuterPadX = 8;
        private const int OuterPadY = 8;
        private const int ItemHeight = 36;
        private const int SepHeight = 11;
        private const int MenuWidth = 336;

        protected override CreateParams CreateParams
        {
            get
            {
                CreateParams cp = base.CreateParams;
                cp.ClassStyle |= CS_DROPSHADOW;
                return cp;
            }
        }

        public ModernTrayMenu(List<ModernMenuEntry> entries)
        {
            _entries = entries;
            FormBorderStyle = FormBorderStyle.None;
            StartPosition = FormStartPosition.Manual;
            ShowInTaskbar = false;
            TopMost = true;
            DoubleBuffered = true;
            KeyPreview = true;
            AutoScaleMode = AutoScaleMode.None;

            RecalculateLayout();

            Deactivate += delegate { Hide(); };
            MouseMove += OnMenuMouseMove;
            MouseLeave += delegate { SetHover(-1); };
            MouseUp += OnMenuMouseUp;
        }

        protected override void OnHandleCreated(EventArgs e)
        {
            base.OnHandleCreated(e);
            try
            {
                int pref = DWMWCP_ROUND;
                DwmSetWindowAttribute(Handle, DWMWA_WINDOW_CORNER_PREFERENCE, ref pref, sizeof(int));
            }
            catch { }
        }

        public void SetEntries(List<ModernMenuEntry> entries)
        {
            _entries.Clear();
            _entries.AddRange(entries);
            RecalculateLayout();
            Invalidate();
        }

        public void ApplyThemeOverride(bool? dark)
        {
            _themeOverride = dark;
            RefreshTheme();
        }

        private static bool DetectWindowsDarkMode()
        {
            try
            {
                using (var key = Registry.CurrentUser.OpenSubKey(@"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"))
                {
                    if (key != null)
                    {
                        object val = key.GetValue("AppsUseLightTheme");
                        if (val != null)
                        {
                            return Convert.ToInt32(val) == 0;
                        }
                    }
                }
            }
            catch { }
            return true;
        }

        private void RefreshTheme()
        {
            _isDark = _themeOverride.HasValue ? _themeOverride.Value : DetectWindowsDarkMode();
            BackColor = _isDark ? Color.FromArgb(30, 36, 48) : Color.FromArgb(255, 255, 255);
            Invalidate();
        }

        private void RecalculateLayout()
        {
            _itemRects.Clear();
            int y = OuterPadY;
            for (int i = 0; i < _entries.Count; i++)
            {
                if (_entries[i].IsSeparator)
                {
                    _itemRects.Add(new Rectangle(OuterPadX, y, MenuWidth - OuterPadX * 2, SepHeight));
                    y += SepHeight;
                }
                else
                {
                    _itemRects.Add(new Rectangle(OuterPadX, y, MenuWidth - OuterPadX * 2, ItemHeight));
                    y += ItemHeight;
                }
            }
            ClientSize = new Size(MenuWidth, y + OuterPadY);
        }

        public void ShowAt(Point anchor)
        {
            RefreshTheme();
            _hoverIndex = -1;

            Rectangle wa = Screen.FromPoint(anchor).WorkingArea;
            int margin = 8;
            int x = anchor.X - Width + 24;
            int y = anchor.Y - Height - 8;

            if (x < wa.Left + margin) { x = wa.Left + margin; }
            if (x + Width > wa.Right - margin) { x = wa.Right - Width - margin; }
            if (y < wa.Top + margin) { y = anchor.Y + 8; }
            if (y + Height > wa.Bottom - margin) { y = wa.Bottom - Height - margin; }
            if (y < wa.Top + margin) { y = wa.Top + margin; }

            Location = new Point(x, y);
            Show();
            SetForegroundWindow(Handle);
            Activate();
        }

        public void SimulateEscape()
        {
            Hide();
        }

        public void SaveRenderToFile(string path)
        {
            using (var bmp = new Bitmap(Width, Height))
            {
                DrawToBitmap(bmp, new Rectangle(0, 0, Width, Height));
                bmp.Save(path, ImageFormat.Png);
            }
        }

        protected override bool ProcessCmdKey(ref Message msg, Keys keyData)
        {
            if (keyData == Keys.Escape)
            {
                Hide();
                return true;
            }
            if (keyData == Keys.Down)
            {
                MoveSelection(1);
                return true;
            }
            if (keyData == Keys.Up)
            {
                MoveSelection(-1);
                return true;
            }
            if (keyData == Keys.Enter && _hoverIndex >= 0 && _hoverIndex < _entries.Count && !_entries[_hoverIndex].IsSeparator)
            {
                InvokeEntry(_entries[_hoverIndex]);
                return true;
            }
            return base.ProcessCmdKey(ref msg, keyData);
        }

        private void MoveSelection(int delta)
        {
            int idx = _hoverIndex;
            for (int step = 0; step < _entries.Count; step++)
            {
                idx = (idx + delta + _entries.Count) % _entries.Count;
                if (!_entries[idx].IsSeparator)
                {
                    SetHover(idx);
                    return;
                }
            }
        }

        private void SetHover(int index)
        {
            if (_hoverIndex != index)
            {
                _hoverIndex = index;
                Invalidate();
            }
        }

        private void OnMenuMouseMove(object sender, MouseEventArgs e)
        {
            for (int i = 0; i < _entries.Count; i++)
            {
                if (!_entries[i].IsSeparator && _itemRects[i].Contains(e.Location))
                {
                    SetHover(i);
                    Cursor = Cursors.Hand;
                    return;
                }
            }
            SetHover(-1);
            Cursor = Cursors.Default;
        }

        private void OnMenuMouseUp(object sender, MouseEventArgs e)
        {
            if (e.Button != MouseButtons.Left) { return; }
            for (int i = 0; i < _entries.Count; i++)
            {
                if (!_entries[i].IsSeparator && _itemRects[i].Contains(e.Location))
                {
                    InvokeEntry(_entries[i]);
                    return;
                }
            }
        }

        private void InvokeEntry(ModernMenuEntry entry)
        {
            Hide();
            if (entry.Callback != null)
            {
                BeginInvoke(entry.Callback);
            }
        }

        private static GraphicsPath RoundedRect(Rectangle r, int radius)
        {
            int d = radius * 2;
            var path = new GraphicsPath();
            path.AddArc(r.X, r.Y, d, d, 180, 90);
            path.AddArc(r.Right - d, r.Y, d, d, 270, 90);
            path.AddArc(r.Right - d, r.Bottom - d, d, d, 0, 90);
            path.AddArc(r.X, r.Bottom - d, d, d, 90, 90);
            path.CloseFigure();
            return path;
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            Graphics g = e.Graphics;
            g.SmoothingMode = SmoothingMode.AntiAlias;
            g.TextRenderingHint = TextRenderingHint.ClearTypeGridFit;

            Color bg = _isDark ? Color.FromArgb(30, 36, 48) : Color.FromArgb(255, 255, 255);
            Color border = _isDark ? Color.FromArgb(52, 63, 82) : Color.FromArgb(216, 224, 236);
            Color hoverBg = _isDark ? Color.FromArgb(44, 54, 74) : Color.FromArgb(238, 244, 255);
            Color textCol = _isDark ? Color.FromArgb(241, 245, 249) : Color.FromArgb(15, 23, 42);
            Color accentCol = _isDark ? Color.FromArgb(96, 165, 250) : Color.FromArgb(29, 78, 216);
            Color dangerCol = _isDark ? Color.FromArgb(248, 113, 113) : Color.FromArgb(220, 38, 38);
            Color sepCol = _isDark ? Color.FromArgb(49, 59, 77) : Color.FromArgb(226, 232, 240);

            using (var bgBrush = new SolidBrush(bg))
            {
                g.FillRectangle(bgBrush, ClientRectangle);
            }
            using (var borderPen = new Pen(border, 1f))
            {
                g.DrawRectangle(borderPen, 0, 0, Width - 1, Height - 1);
            }

            using (var normalFont = new Font("Segoe UI", 9.5f, FontStyle.Regular))
            using (var boldFont = new Font("Segoe UI", 9.5f, FontStyle.Bold))
            using (var glyphFont = new Font("Segoe MDL2 Assets", 10.5f, FontStyle.Regular))
            using (var sepPen = new Pen(sepCol, 1f))
            using (var hoverBrush = new SolidBrush(hoverBg))
            {
                for (int i = 0; i < _entries.Count; i++)
                {
                    ModernMenuEntry entry = _entries[i];
                    Rectangle rect = _itemRects[i];

                    if (entry.IsSeparator)
                    {
                        int midY = rect.Top + rect.Height / 2;
                        g.DrawLine(sepPen, rect.Left + 6, midY, rect.Right - 6, midY);
                        continue;
                    }

                    if (i == _hoverIndex)
                    {
                        using (var pill = RoundedRect(rect, 6))
                        {
                            g.FillPath(hoverBrush, pill);
                        }
                    }

                    Color fg = entry.IsDanger ? dangerCol : (entry.IsPrimary ? accentCol : textCol);
                    Font textFont = entry.IsPrimary ? boldFont : normalFont;

                    using (var fgBrush = new SolidBrush(fg))
                    {
                        var glyphRect = new Rectangle(rect.Left + 10, rect.Top, 22, rect.Height);
                        var sfGlyph = new StringFormat { Alignment = StringAlignment.Center, LineAlignment = StringAlignment.Center };
                        g.DrawString(entry.Glyph, glyphFont, fgBrush, glyphRect, sfGlyph);

                        var textRect = new Rectangle(rect.Left + 38, rect.Top, rect.Width - 46, rect.Height);
                        var sfText = new StringFormat { Alignment = StringAlignment.Near, LineAlignment = StringAlignment.Center, Trimming = StringTrimming.EllipsisCharacter };
                        g.DrawString(entry.Text, textFont, fgBrush, textRect, sfText);
                    }
                }
            }
        }
    }
}
