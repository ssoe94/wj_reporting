using System;
using System.Diagnostics;
using System.Globalization;
using System.IO;

namespace WjVision
{
    internal interface IResultLine
    {
        void SelectResultLine();
        bool ReadInversion();
        void SetInversion(bool inverted);
    }

    internal sealed class RisingInput
    {
        private bool armed;

        public bool Observe(bool high)
        {
            if (!high)
            {
                armed = true;
                return false;
            }

            bool trigger = armed;
            armed = false;
            return trigger;
        }
    }

    internal sealed class PlcResult
    {
        private readonly int channel, pulseMs;

        public PlcResult(int channel, int pulseMs)
        {
            if (channel != 1 && channel != 2)
                throw new ArgumentOutOfRangeException("channel");
            if (pulseMs < 1 || pulseMs > 5000)
                throw new InvalidDataException("Verify the automatic NG pulse duration (1–5000 ms for this trial).");
            this.channel = channel;
            this.pulseMs = pulseMs;
        }

        public static PlcResult FromSettings(TrialSettings settings)
        {
            int duration;
            if (!Int32.TryParse(settings.Required("verifiedNgPulseMs"), NumberStyles.None,
                    CultureInfo.InvariantCulture, out duration))
                throw new InvalidDataException("Verify the automatic NG pulse duration.");
            return new PlcResult(settings.CameraChannel, duration);
        }

        // A successful automatic inspection has no dedicated OK pulse in this profile.
        private static bool ShouldPulse(string verdict)
        {
            if (verdict == "NG") return true;
            if (verdict == "OK") return false;
            throw new InvalidDataException("Unmapped automatic result.");
        }

        public void WriteShadow(TextWriter writer, int row, string verdict)
        {
            bool pulse = ShouldPulse(verdict);
            writer.WriteLine(pulse ? "{0}\t{1}\tNG\t1\ttrue\t{2}\tfalse" : "{0}\t{1}\tOK\t-\t-\t0\t-",
                row, channel, pulseMs);
        }

        public void Send(IResultLine line, string verdict, Action requireOwner, Action<int> hold)
        {
            if (!ShouldPulse(verdict)) return;
            requireOwner();
            line.SelectResultLine();
            if (line.ReadInversion())
                throw new InvalidOperationException("NG line is already inverted. Stop and check the controller.");

            // An SDK error after commanding the line leaves delivery uncertain. Do not repeat a pulse.
            // Return the same exclusively held line to the measured idle state before releasing it.
            try
            {
                line.SetInversion(true);
                Stopwatch asserted = Stopwatch.StartNew();
                if (!line.ReadInversion())
                    throw new InvalidOperationException("NG line did not confirm inversion.");
                long remaining = pulseMs - asserted.ElapsedMilliseconds;
                if (remaining <= 0)
                    throw new TimeoutException("NG line confirmation exceeded the verified hold interval.");
                hold((int)remaining);
            }
            finally
            {
                try
                {
                    line.SetInversion(false);
                    if (line.ReadInversion())
                        throw new InvalidOperationException("NG line remains inverted.");
                }
                catch (Exception error)
                {
                    throw new IOException("NG line idle state is uncertain. Keep the equipment stopped.", error);
                }
            }
        }
    }
}
