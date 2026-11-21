using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Reflection;
using System.Threading;
using System.Windows.Forms;

namespace WjVision
{
    internal sealed class TrialSettings
    {
        private readonly Dictionary<string, string> values = new Dictionary<string, string>(StringComparer.Ordinal);
        public TrialSettings(string path)
        {
            if (new FileInfo(path).Length > 16 * 1024)
                throw new InvalidDataException("Trial configuration is too large.");
            foreach (string line in File.ReadLines(path))
            {
                if (String.IsNullOrWhiteSpace(line) || line.TrimStart().StartsWith("#", StringComparison.Ordinal))
                    continue;
                int delimiter = line.IndexOf('=');
                if (delimiter <= 0) throw new InvalidDataException("Use key=value in trial configuration.");
                values.Add(line.Substring(0, delimiter).Trim(), line.Substring(delimiter + 1).Trim());
            }
            string language = Required("language");
            if (language != "ko" && language != "zh")
                throw new InvalidDataException("Select language ko or zh.");
        }
        public int CameraChannel
        {
            get
            {
                string selected = Required("cameraChannel");
                if (selected == "1") return 1;
                if (selected == "2") return 2;
                throw new InvalidDataException("Select inspection camera channel 1 or 2.");
            }
        }

        public string Optional(string key, string fallback)
        {
            string value;
            return values.TryGetValue(key, out value) ? value : fallback;
        }

        public string Required(string key)
        {
            string value;
            if (!values.TryGetValue(key, out value) || String.IsNullOrWhiteSpace(value))
                throw new InvalidDataException("Missing trial setting " + key);
            return value;
        }
    }

    internal static class Program
    {
        [STAThread]
        private static int Main(string[] args)
        {
            try
            {
                if (args.Length == 1 && args[0] == "--protocol-selftest")
                {
                    ProtocolChecks.Run();
                    return 0;
                }
                if (Environment.OSVersion.Platform != PlatformID.Win32NT)
                    throw new PlatformNotSupportedException("Windows and installed vendor runtimes are required.");
                if (args.Length != 2 || (args[0] != "--replay" && args[0] != "--camera-trial" &&
                    args[0] != "--plc-trial"))
                    throw new InvalidDataException("Use --replay, --camera-trial or --plc-trial with a settings file.");

                string[] references = File.ReadAllLines(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "sdk-paths.txt"));
                if (references.Length != 2 || !Directory.Exists(references[0]) || !Directory.Exists(references[1]))
                    throw new DirectoryNotFoundException("Installed SDK paths from build.ps1 are required.");
                AppDomain.CurrentDomain.AssemblyResolve += delegate(object sender, ResolveEventArgs request)
                {
                    AssemblyName name = new AssemblyName(request.Name);
                    string dir = name.Name.StartsWith("Cognex.VisionPro", StringComparison.Ordinal)
                        ? references[0] : name.Name == "MvCamCtrl.NET" ? references[1] : null;
                    if (dir == null) return null;
                    string candidate = Path.Combine(dir, name.Name + ".dll");
                    if (!File.Exists(candidate)) return null;
                    AssemblyName identity = AssemblyName.GetAssemblyName(candidate);
                    if (name.FullName != identity.FullName)
                        return null;
                    return Assembly.LoadFrom(candidate);
                };
                TrialSettings settings = new TrialSettings(args[1]);
                bool camera = args[0] != "--replay";
                bool plcLive = args[0] == "--plc-trial";
                string plcMode = settings.Optional("plcMode", "off");
                if ((plcLive && plcMode != "gpio-live") ||
                    (!plcLive && plcMode != "off" && (camera || plcMode != "shadow")))
                    throw new InvalidDataException("PLC mode and requested trial do not agree.");
                using (Mutex owner = new Mutex(false, "Global\\WJ.Vision.Prototype"))
                {
                    bool acquired;
                    try { acquired = owner.WaitOne(0); }
                    catch (AbandonedMutexException) { acquired = true; }
                    if (!acquired) throw new InvalidOperationException("Another WJ Vision trial is open.");
                    try
                    {
                        if (camera) MvsCamera.RequireSlvStopped();
                        Application.EnableVisualStyles();
                        Application.SetCompatibleTextRenderingDefault(false);
                        using (TrialWindow window = new TrialWindow(settings, camera, plcMode))
                        {
                            Application.Run(window);
                            return window.AllMatched ? 0 : 1;
                        }
                    }
                    finally { owner.ReleaseMutex(); }
                }
            }
            catch (Exception error)
            {
                MessageBox.Show(error.GetType().Name + ": " + error.Message, "WJ Vision");
                return 2;
            }
        }
    }

    internal sealed class TrialWindow : Form
    {
        private readonly TrialSettings settings;
        private readonly bool live, zh;
        private readonly string plcMode;
        private readonly PictureBox current = new PictureBox();
        private readonly PictureBox lastNg = new PictureBox();
        private readonly Label status = new Label();
        private readonly Label totals = new Label();
        private readonly System.Windows.Forms.Timer refresh = new System.Windows.Forms.Timer();
        private readonly object statusLock = new object();
        private Bitmap pendingFrame, pendingNg;
        private string pendingStatus, pendingTotals;
        private volatile bool stopping, matched;
        private Thread worker;
        private int ok, ng, differences;

        public bool AllMatched { get { return matched; } }

        public TrialWindow(TrialSettings settings, bool live, string plcMode)
        {
            this.settings = settings;
            this.live = live;
            this.plcMode = plcMode;
            zh = settings.Required("language") == "zh";
            Text = "WJ Vision";
            ClientSize = new Size(880, 620);
            MinimumSize = new Size(700, 480);
            Font = new Font("Microsoft YaHei UI", 12);
            BackColor = Color.White;
            TableLayoutPanel panel = new TableLayoutPanel();
            panel.Dock = DockStyle.Fill;
            panel.Padding = new Padding(12);
            panel.ColumnCount = 2;
            panel.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 65));
            panel.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 35));
            panel.RowCount = 3;
            panel.RowStyles.Add(new RowStyle(SizeType.Absolute, 44));
            panel.RowStyles.Add(new RowStyle(SizeType.Absolute, 34));
            panel.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            status.Dock = DockStyle.Fill;
            totals.Dock = DockStyle.Fill;
            status.Text = Label("장치 확인 중 • PLC 출력 차단", "检查设备 • PLC输出禁用");
            totals.Text = "OK 0    NG 0";
            panel.Controls.Add(status, 0, 0);
            panel.SetColumnSpan(status, 2);
            panel.Controls.Add(totals, 0, 1);
            Label ngLabel = new Label();
            ngLabel.Dock = DockStyle.Fill;
            ngLabel.Text = Label("마지막 NG", "最后一次 NG");
            panel.Controls.Add(ngLabel, 1, 1);
            AddViewer(panel, current, 0);
            AddViewer(panel, lastNg, 1);
            Controls.Add(panel);

            refresh.Interval = 125;
            refresh.Tick += delegate { UpdateView(); };
            Shown += delegate
            {
                refresh.Start();
                worker = new Thread(Work);
                worker.SetApartmentState(ApartmentState.STA);
                worker.Start();
            };
            FormClosing += delegate(object sender, FormClosingEventArgs e)
            {
                stopping = true;
                if (worker != null && worker.IsAlive)
                {
                    e.Cancel = true;
                    status.Text = Label("현재 검사를 정리하는 중", "正在结束当前检测");
                }
            };
            FormClosed += delegate
            {
                refresh.Dispose();
                if (current.Image != null) current.Image.Dispose();
                if (lastNg.Image != null) lastNg.Image.Dispose();
                if (pendingFrame != null) pendingFrame.Dispose();
                if (pendingNg != null) pendingNg.Dispose();
            };
        }

        private static void AddViewer(TableLayoutPanel layout, PictureBox box, int column)
        {
            box.Dock = DockStyle.Fill;
            box.BackColor = Color.FromArgb(242, 245, 249);
            box.SizeMode = PictureBoxSizeMode.Zoom;
            layout.Controls.Add(box, column, 2);
        }

        private string Label(string ko, string cn) { return zh ? cn : ko; }

        private void Work()
        {
            try
            {
                if (live && settings.Required("imageType") != "mono8")
                    throw new InvalidDataException("The MVS camera trial requires Mono8. RGB24 is replay-only.");
                PlcResult plc = plcMode == "off" ? null : PlcResult.FromSettings(settings);
                VppInspection inspection = new VppInspection(settings);
                if (live) RunCamera(inspection, plc);
                else RunReplay(inspection, plc);
            }
            catch (Exception error)
            {
                matched = false;
                Publish(null, null, Label("시험 중단", "试验停止") + " " + error.GetType().Name + ": " + error.Message);
            }
        }

        private void RunReplay(VppInspection inspection, PlcResult plc)
        {
            string manifest = settings.Required("replayManifest");
            if (!Path.IsPathRooted(manifest) || new FileInfo(manifest).Length > 4 * 1024 * 1024)
                throw new InvalidDataException("Use an absolute trial manifest under 4 MiB.");
            string report = settings.Required("replayResult");
            if (!Path.IsPathRooted(report) || Path.GetExtension(report) != ".tsv")
                throw new InvalidDataException("Choose an absolute new .tsv result in the trial directory.");
            int rowNumber = 0;
            using (FileStream file = File.Open(report, FileMode.CreateNew, FileAccess.Write, FileShare.Read))
            using (StreamWriter writer = new StreamWriter(file))
            using (TextWriter shadow = OpenShadow(plc))
            {
                writer.WriteLine("row\texpected\tactual");
                foreach (string row in File.ReadLines(manifest))
                {
                    if (stopping) return;
                    if (++rowNumber == 1)
                    {
                        if (row != "image\texpected")
                            throw new InvalidDataException("Invalid replay TSV header.");
                        continue;
                    }
                    if (rowNumber > 10001) throw new InvalidDataException("Replay trial is limited to 10,000 images.");
                    string[] fields = row.Split('\t');
                    if (fields.Length != 2 || !Path.IsPathRooted(fields[0]) ||
                        (fields[1] != "OK" && fields[1] != "NG"))
                        throw new InvalidDataException("Invalid replay row " + rowNumber);
                    string path = fields[0];
                    string ext = Path.GetExtension(path).ToLowerInvariant();
                    if ((ext != ".bmp" && ext != ".png") || new FileInfo(path).Length > 64 * 1024 * 1024)
                        throw new InvalidDataException("Invalid trial BMP/PNG file at row " + rowNumber);
                    using (Bitmap frame = new Bitmap(path))
                    {
                        if ((long)frame.Width * frame.Height > 32L * 1024 * 1024)
                            throw new InvalidDataException("Replay frame exceeds the trial pixel limit.");
                        string actual = inspection.Inspect(frame);
                        if (actual != fields[1]) ++differences;
                        writer.WriteLine("{0}\t{1}\t{2}", rowNumber, fields[1], actual);
                        if (shadow != null) plc.WriteShadow(shadow, rowNumber, actual);
                        Record(frame, actual, Label("재생 중", "正在回放") + " " + (rowNumber - 1));
                    }
                }
                matched = rowNumber > 1 && differences == 0 && ok > 0 && ng > 0;
                writer.WriteLine("#complete\t" + (matched ? "match" : "pending"));
                if (shadow != null) shadow.WriteLine("#complete\t" + (matched ? "match" : "pending"));
            }
            string summary = String.Format("OK {0}  NG {1}  {2} {3}", ok, ng, Label("불일치", "不一致"), differences);
            Publish(null, null, Label("재생 종료", "回放完成") + "   " + summary +
                (matched ? "" : Label("   판정 검증 보류", "   判定验证待定")));
        }

        private TextWriter OpenShadow(PlcResult plc)
        {
            if (plc == null) return null;
            string path = settings.Required("shadowResult");
            if (!Path.IsPathRooted(path) || Path.GetExtension(path) != ".tsv")
                throw new InvalidDataException("Choose an absolute new .tsv shadow result.");
            TextWriter writer = new StreamWriter(File.Open(path, FileMode.CreateNew, FileAccess.Write, FileShare.Read));
            try
            {
                writer.WriteLine("row\tcamera\tverdict\tline\tinvert\thold_ms\trestore");
                return writer;
            }
            catch
            {
                writer.Dispose();
                throw;
            }
        }

        private void RunCamera(VppInspection inspection, PlcResult plc)
        {
            MvsCamera camera = new MvsCamera(settings, plc != null);
            Exception fault = null;
            try
            {
                string active = plc == null
                    ? Label("카메라 시험 • PLC 출력 차단", "相机试验 • PLC输出禁用")
                    : Label("격리된 NG 출력 시험", "隔离的NG输出试验");
                Publish(null, null, active);
                Stopwatch clock = Stopwatch.StartNew();
                RisingInput input = new RisingInput();
                long lastFrame = 0;
                while (!stopping && clock.Elapsed < TimeSpan.FromMinutes(5))
                {
                    if (plc != null)
                    {
                        if (!input.Observe(camera.ReadInspectionInput())) { Thread.Sleep(100); continue; }
                        camera.ClearFrames();
                        // Discard the frame that may have been exposing when the input changed.
                        using (Bitmap transition = camera.NextFrame())
                        {
                            if (transition == null)
                                throw new IOException("No transition frame after the inspection input edge.");
                        }
                    }

                    using (Bitmap frame = camera.NextFrame())
                    {
                        if (frame == null)
                        {
                            if (plc != null || clock.ElapsedMilliseconds - lastFrame > 10000)
                                throw new IOException("No inspection frame within the trial window.");
                            continue;
                        }
                        if (stopping) break;
                        MvsCamera.RequireSlvStopped();
                        lastFrame = clock.ElapsedMilliseconds;
                        string verdict = inspection.Inspect(frame);
                        if (stopping) break;
                        if (plc != null) plc.Send(camera, verdict, MvsCamera.RequireSlvStopped, Thread.Sleep);
                        Record(frame, verdict, active);
                    }
                }
            }
            catch (Exception error)
            {
                fault = error;
                throw;
            }
            finally
            {
                MvsCamera.Release(camera, fault);
            }
            matched = ok + ng > 0;
            Publish(null, null, Label("카메라 시험 종료 • 장치 해제", "相机试验结束 • 设备已释放"));
        }

        private void Record(Bitmap frame, string verdict, string state)
        {
            if (verdict == "OK") ++ok; else ++ng;
            Publish(frame, verdict, state);
        }

        private void Publish(Bitmap frame, string verdict, string state)
        {
            lock (statusLock)
            {
                if (frame != null)
                {
                    if (pendingFrame != null) pendingFrame.Dispose();
                    pendingFrame = Preview(frame);
                    if (verdict == "NG")
                    {
                        if (pendingNg != null) pendingNg.Dispose();
                        pendingNg = Preview(frame);
                    }
                }
                pendingStatus = state;
                pendingTotals = String.Format("OK {0}    NG {1}    {2} {3}", ok, ng, Label("불일치", "不一致"), differences);
            }
        }

        private static Bitmap Preview(Bitmap source)
        {
            double scale = Math.Min(1, 768.0 / Math.Max(source.Width, source.Height));
            return new Bitmap(source, Math.Max(1, (int)(source.Width * scale)), Math.Max(1, (int)(source.Height * scale)));
        }

        private void UpdateView()
        {
            if (stopping && (worker == null || !worker.IsAlive)) { Close(); return; }
            lock (statusLock)
            {
                if (pendingStatus != null) status.Text = pendingStatus;
                if (pendingTotals != null) totals.Text = pendingTotals;
                SwapImage(current, ref pendingFrame);
                SwapImage(lastNg, ref pendingNg);
            }
        }

        private static void SwapImage(PictureBox box, ref Bitmap pending)
        {
            if (pending == null) return;
            Image prior = box.Image;
            box.Image = pending;
            pending = null;
            if (prior != null) prior.Dispose();
        }
    }
}
