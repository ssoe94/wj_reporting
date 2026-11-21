using System;
using System.Drawing;
using System.IO;
using System.Security.Cryptography;
using Cognex.VisionPro;
using Cognex.VisionPro.ToolBlock;

namespace WjVision
{
    internal sealed class VppInspection
    {
        private readonly CogToolBlock block;
        private readonly string input, output, ok, ng;
        private readonly bool color;

        public VppInspection(TrialSettings settings)
        {
            // Only a locally verified vendor VPP may be deserialized.
            string path = settings.Required("vpp");
            if (!Path.IsPathRooted(path) ||
                !String.Equals(Path.GetExtension(path), ".vpp", StringComparison.OrdinalIgnoreCase))
                throw new InvalidDataException("An absolute VPP path is required.");

            using (FileStream file = File.Open(path, FileMode.Open, FileAccess.Read, FileShare.Read))
            using (SHA256 hasher = SHA256.Create())
            {
                string actual = BitConverter.ToString(hasher.ComputeHash(file)).Replace("-", "");
                if (!String.Equals(actual, settings.Required("vppSha256"), StringComparison.OrdinalIgnoreCase))
                    throw new InvalidDataException("VPP fingerprint differs from the verified copy.");
                // The verification handle prevents replacement or modification while loading.
                block = CogSerializer.LoadObjectFromFile(path) as CogToolBlock;
            }
            if (block == null)
                throw new InvalidDataException("This trial requires a standalone CogToolBlock VPP.");

            input = settings.Required("imageInput");
            output = settings.Required("verdictOutput");
            ok = settings.Required("okValue");
            ng = settings.Required("ngValue");
            string pixelType = settings.Required("imageType");
            if (ok == ng || (pixelType != "mono8" && pixelType != "rgb24"))
                throw new InvalidDataException("Review the image and exact verdict terminal values.");
            color = pixelType == "rgb24";
            Type supplied = color ? typeof(CogImage24PlanarColor) : typeof(CogImage8Grey);
            if (!block.Inputs[input].ValueType.IsAssignableFrom(supplied) ||
                block.Outputs[output].ValueType != typeof(string))
                throw new InvalidDataException("The configured VPP terminal types differ from this trial adapter.");
        }

        public string Inspect(Bitmap frame)
        {
            ICogImage image = color
                ? (ICogImage)new CogImage24PlanarColor(frame)
                : new CogImage8Grey(frame);
            block.Inputs[input].Value = image;
            block.Run();
            CogToolResultConstants state = block.RunStatus.Result;
            if (state != CogToolResultConstants.Accept && state != CogToolResultConstants.Reject)
                throw new InvalidDataException("VPP run did not produce a confirmed decision.");
            string verdict = block.Outputs[output].Value as string;
            if (String.Equals(verdict, ok, StringComparison.Ordinal))
                return "OK";
            if (String.Equals(verdict, ng, StringComparison.Ordinal))
                return "NG";
            throw new InvalidDataException("Unmapped VPP decision. Trial stopped.");
        }
    }
}
