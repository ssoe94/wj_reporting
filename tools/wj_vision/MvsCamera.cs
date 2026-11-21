using System;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Imaging;
using System.IO;
using System.Runtime.InteropServices;
using MvCamCtrl.NET;

namespace WjVision
{
    internal sealed class MvsCamera : IDisposable, IResultLine
    {
        private const int MaxFrameBytes = 32 * 1024 * 1024;
        private const int NoFrame = unchecked((int)0x80000007);
        private const uint Mono8 = 0x01080001;
        private readonly MyCamera camera;
        private IntPtr buffer;
        private bool created, opened, grabbing;

        internal static void RequireSlvStopped()
        {
            Process[] running = Process.GetProcesses();
            try
            {
                foreach (Process process in running)
                {
                    string name;
                    try { name = process.ProcessName; }
                    catch (InvalidOperationException) { continue; } // Exited during enumeration.
                    if (name.StartsWith("SLV_Standard", StringComparison.OrdinalIgnoreCase))
                        throw new InvalidOperationException("Close the vendor process first.");
                }
            }
            finally
            {
                foreach (Process process in running) process.Dispose();
            }
        }

        public MvsCamera(TrialSettings settings, bool plcTrial)
        {
            RequireSlvStopped();
            camera = new MyCamera();
            try
            {
                MyCamera.MV_CC_DEVICE_INFO device = Select(settings.Required("cameraSerial"));
                RequireSlvStopped();
                Check(camera.MV_CC_CreateDevice_NET(ref device), "MVS create");
                created = true;
                Check(camera.MV_CC_OpenDevice_NET(MyCamera.MV_ACCESS_Exclusive, 0), "MVS exclusive open");
                opened = true;
                MyCamera.MVCC_ENUMVALUE mode = new MyCamera.MVCC_ENUMVALUE();
                Check(camera.MV_CC_GetEnumValue_NET("TriggerMode", ref mode), "MVS trigger mode");
                if (mode.nCurValue.ToString(System.Globalization.CultureInfo.InvariantCulture) !=
                    settings.Required("verifiedTriggerMode"))
                    throw new InvalidDataException("Camera trigger mode differs from trial baseline.");
                if (plcTrial)
                {
                    MyCamera.MVCC_ENUMVALUE acquisition = new MyCamera.MVCC_ENUMVALUE();
                    Check(camera.MV_CC_GetEnumValue_NET("AcquisitionMode", ref acquisition), "MVS acquisition mode");
                    if (mode.nCurValue != 0 || acquisition.nCurValue != 2)
                        throw new InvalidDataException("The NG output trial requires verified continuous acquisition.");
                    SelectResultLine();
                    VerifyEnumNode(settings, "LineMode", "verifiedLineMode");
                    VerifyEnumNode(settings, "LineSource", "verifiedLineSource");
                    if (ReadInversion())
                        throw new InvalidDataException("NG line is not in the measured idle state.");
                }
                if (mode.nCurValue != 0)
                {
                    MyCamera.MVCC_ENUMVALUE source = new MyCamera.MVCC_ENUMVALUE();
                    Check(camera.MV_CC_GetEnumValue_NET("TriggerSource", ref source), "MVS trigger source");
                    if (source.nCurValue.ToString(System.Globalization.CultureInfo.InvariantCulture) !=
                        settings.Required("verifiedTriggerSource"))
                        throw new InvalidDataException("Camera trigger source differs from trial baseline.");
                }
                buffer = Marshal.AllocHGlobal(MaxFrameBytes);
                Check(camera.MV_CC_StartGrabbing_NET(), "MVS start");
                grabbing = true;
            }
            catch (Exception error)
            {
                Release(this, error);
                throw;
            }
        }

        internal static void Release(MvsCamera camera, Exception earlier)
        {
            try { camera.Dispose(); }
            catch (Exception cleanup)
            {
                if (earlier == null) throw;
                throw new IOException(earlier.Message + " Camera release also failed. Keep equipment stopped.",
                    new AggregateException(earlier, cleanup));
            }
        }

        private void VerifyEnumNode(TrialSettings settings, string node, string setting)
        {
            MyCamera.MVCC_ENUMVALUE value = new MyCamera.MVCC_ENUMVALUE();
            Check(camera.MV_CC_GetEnumValue_NET(node, ref value), "MVS verify " + node);
            if (value.nCurValue.ToString(System.Globalization.CultureInfo.InvariantCulture) != settings.Required(setting))
                throw new InvalidDataException("Camera " + node + " differs from the measured output baseline.");
        }

        private static MyCamera.MV_CC_DEVICE_INFO Select(string serial)
        {
            MyCamera.MV_CC_DEVICE_INFO_LIST list = new MyCamera.MV_CC_DEVICE_INFO_LIST();
            Check(MyCamera.MV_CC_EnumDevices_NET(MyCamera.MV_GIGE_DEVICE | MyCamera.MV_USB_DEVICE, ref list),
                "MVS enumerate");
            MyCamera.MV_CC_DEVICE_INFO selected = new MyCamera.MV_CC_DEVICE_INFO();
            int matches = 0;
            for (int i = 0; i < list.nDeviceNum; ++i)
            {
                MyCamera.MV_CC_DEVICE_INFO candidate = (MyCamera.MV_CC_DEVICE_INFO)Marshal.PtrToStructure(
                    list.pDeviceInfo[i], typeof(MyCamera.MV_CC_DEVICE_INFO));
                string current;
                if (candidate.nTLayerType == MyCamera.MV_GIGE_DEVICE)
                {
                    MyCamera.MV_GIGE_DEVICE_INFO info = (MyCamera.MV_GIGE_DEVICE_INFO)MyCamera.ByteToStruct(
                        candidate.SpecialInfo.stGigEInfo, typeof(MyCamera.MV_GIGE_DEVICE_INFO));
                    current = info.chSerialNumber;
                }
                else if (candidate.nTLayerType == MyCamera.MV_USB_DEVICE)
                {
                    MyCamera.MV_USB3_DEVICE_INFO info = (MyCamera.MV_USB3_DEVICE_INFO)MyCamera.ByteToStruct(
                        candidate.SpecialInfo.stUsb3VInfo, typeof(MyCamera.MV_USB3_DEVICE_INFO));
                    current = info.chSerialNumber;
                }
                else { continue; }
                if (!String.Equals(current, serial, StringComparison.Ordinal)) continue;
                selected = candidate;
                ++matches;
            }
            if (matches != 1)
                throw new InvalidOperationException("The selected camera must match exactly one enumerated device.");
            return selected;
        }

        public bool ReadInspectionInput()
        {
            Check(camera.MV_CC_SetEnumValue_NET("LineSelector", 0), "MVS select inspection input");
            bool value = false;
            Check(camera.MV_CC_GetBoolValue_NET("LineStatus", ref value), "MVS inspection input");
            return value;
        }

        public void ClearFrames()
        {
            Check(camera.MV_CC_ClearImageBuffer_NET(), "MVS clear queued frames");
        }

        public void SelectResultLine()
        {
            Check(camera.MV_CC_SetEnumValue_NET("LineSelector", 1), "MVS select NG result line");
        }

        public bool ReadInversion()
        {
            bool value = false;
            Check(camera.MV_CC_GetBoolValue_NET("LineInverter", ref value), "MVS read NG line");
            return value;
        }

        public void SetInversion(bool inverted)
        {
            Check(camera.MV_CC_SetBoolValue_NET("LineInverter", inverted), "MVS set NG line");
        }

        public Bitmap NextFrame()
        {
            MyCamera.MV_FRAME_OUT_INFO_EX frame = new MyCamera.MV_FRAME_OUT_INFO_EX();
            int result = camera.MV_CC_GetOneFrameTimeout_NET(buffer, MaxFrameBytes, ref frame, 250);
            if (result == NoFrame) return null;
            Check(result, "MVS frame");
            int width = frame.nWidth, height = frame.nHeight;
            if ((uint)frame.enPixelType != Mono8 || width < 1 || height < 1 ||
                (long)width * height != frame.nFrameLen || frame.nFrameLen > MaxFrameBytes)
                throw new InvalidDataException("This trial requires tightly packed Mono8 frames within 32 MiB.");
            Bitmap bitmap = new Bitmap(width, height, PixelFormat.Format8bppIndexed);
            try
            {
                ColorPalette palette = bitmap.Palette;
                for (int i = 0; i < 256; i++) palette.Entries[i] = Color.FromArgb(i, i, i);
                bitmap.Palette = palette;
                BitmapData pixels = bitmap.LockBits(new Rectangle(0, 0, width, height),
                    ImageLockMode.WriteOnly, PixelFormat.Format8bppIndexed);
                try
                {
                    byte[] row = new byte[width];
                    for (int y = 0; y < height; y++)
                    {
                        Marshal.Copy(IntPtr.Add(buffer, y * width), row, 0, width);
                        Marshal.Copy(row, 0, IntPtr.Add(pixels.Scan0, y * pixels.Stride), width);
                    }
                }
                finally { bitmap.UnlockBits(pixels); }
                return bitmap;
            }
            catch
            {
                bitmap.Dispose();
                throw;
            }
        }

        private static void Check(int code, string operation)
        {
            if (code != 0)
                throw new InvalidOperationException(operation + " 0x" + code.ToString("X8"));
        }

        public void Dispose()
        {
            if (buffer != IntPtr.Zero) { Marshal.FreeHGlobal(buffer); buffer = IntPtr.Zero; }
            try { if (grabbing) Check(camera.MV_CC_StopGrabbing_NET(), "MVS stop"); }
            finally
            {
                grabbing = false;
                try { if (opened) Check(camera.MV_CC_CloseDevice_NET(), "MVS close"); }
                finally
                {
                    opened = false;
                    if (created)
                    {
                        created = false;
                        Check(camera.MV_CC_DestroyDevice_NET(), "MVS destroy");
                    }
                }
            }
        }
    }
}
