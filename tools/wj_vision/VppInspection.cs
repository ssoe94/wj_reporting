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
        private const string ImageInput = "CalibImage";
        private const string VerdictOutput = "OUTdata";
        private readonly string ok;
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

            ok = settings.Required("okValue");
            string pixelType = settings.Required("imageType");
            if (ok == "NG" || (pixelType != "mono8" && pixelType != "rgb24"))
                throw new InvalidDataException("Verify the image type and exact passing token in replay.");
            color = pixelType == "rgb24";
            Type supplied = color ? typeof(CogImage24PlanarColor) : typeof(CogImage8Grey);
            if (!block.Inputs[ImageInput].ValueType.IsAssignableFrom(supplied) ||
                block.Outputs[VerdictOutput].ValueType != typeof(string))
                throw new InvalidDataException("The VPP does not expose the inspection image and string verdict terminals.");

            if (settings.CameraChannel == 1)
            {
                bool holeCheck;
                if (!Boolean.TryParse(settings.Required("holeCheck"), out holeCheck) ||
                    block.Inputs["HoleCheck"].ValueType != typeof(bool))
                    throw new InvalidDataException("Verify the first inspection recipe's HoleCheck input.");
                block.Inputs["HoleCheck"].Value = holeCheck;
            }
        }

        public string Inspect(Bitmap frame)
        {
            ICogImage image = color
                ? (ICogImage)new CogImage24PlanarColor(frame)
                : new CogImage8Grey(frame);
            block.Inputs[ImageInput].Value = image;
            block.Run();
            CogToolResultConstants status = block.RunStatus.Result;
            if (status == CogToolResultConstants.Error)
                throw new InvalidDataException("The tool run failed without a verified inspection decision.");
            if (status != CogToolResultConstants.Accept)
                return "NG";
            string verdict = block.Outputs[VerdictOutput].Value as string;
            if (String.Equals(verdict, "NG", StringComparison.Ordinal))
                return "NG";
            if (String.Equals(verdict, ok, StringComparison.Ordinal))
                return "OK";
            throw new InvalidDataException("Unexpected OUTdata on an accepted run. Review the matching recipe.");
        }
    }
}
