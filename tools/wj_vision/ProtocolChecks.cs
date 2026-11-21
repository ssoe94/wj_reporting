using System;
using System.Collections.Generic;
using System.IO;

namespace WjVision
{
    internal static class ProtocolChecks
    {
        private sealed class Line : IResultLine
        {
            public readonly List<string> Calls = new List<string>();
            public bool Inversion, FailOnAssertion, FailOnRestoration;

            public void SelectResultLine() { Calls.Add("select"); }
            public bool ReadInversion() { Calls.Add("read"); return Inversion; }
            public void SetInversion(bool inverted)
            {
                Calls.Add(inverted ? "assert" : "restore");
                if (inverted && FailOnAssertion) throw new TimeoutException();
                if (!inverted && FailOnRestoration) throw new IOException();
                Inversion = inverted;
            }
        }

        private static void Equal(string expected, string actual)
        {
            if (expected != actual)
                throw new InvalidOperationException("Protocol fixture mismatch.");
        }

        public static void Run()
        {
            PlcResult result = new PlcResult(1, 137);
            Line line = new Line();
            Action owner = delegate { line.Calls.Add("owner"); };
            Action<int> hold = delegate(int ms)
            {
                if (ms < 1 || ms > 137) throw new InvalidOperationException("Fixture duration is outside the expected range.");
                line.Calls.Add("hold");
            };

            result.Send(line, "OK", owner, hold);
            Equal("", String.Join(",", line.Calls));
            result.Send(line, "NG", owner, hold);
            Equal("owner,select,read,assert,read,hold,restore,read", String.Join(",", line.Calls));
            if (line.Inversion) throw new InvalidOperationException("Fixture did not return to idle.");

            line.Calls.Clear();
            line.FailOnAssertion = true;
            bool timeout = false;
            try { result.Send(line, "NG", owner, hold); }
            catch (TimeoutException) { timeout = true; }
            if (!timeout) throw new InvalidOperationException("Fixture timeout was not reported.");
            Equal("owner,select,read,assert,restore,read", String.Join(",", line.Calls));

            line.Calls.Clear();
            line.FailOnAssertion = false;
            line.FailOnRestoration = true;
            bool uncertain = false;
            try { result.Send(line, "NG", owner, hold); }
            catch (IOException) { uncertain = true; }
            if (!uncertain || !line.Inversion) throw new InvalidOperationException("Fixture uncertain idle was not reported.");

            RisingInput input = new RisingInput();
            if (input.Observe(true) || input.Observe(false) || !input.Observe(true) || input.Observe(true))
                throw new InvalidOperationException("Fixture input armed without a fresh rising edge.");

            using (StringWriter trace = new StringWriter())
            {
                new PlcResult(2, 137).WriteShadow(trace, 4, "NG");
                Equal("4\t2\tNG\t1\ttrue\t137\tfalse", trace.ToString().TrimEnd());
            }
        }
    }
}
