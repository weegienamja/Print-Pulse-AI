using System;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Reflection;
using System.Runtime.Serialization;
using System.Runtime.Serialization.Json;
using System.Windows.Forms;

[assembly: AssemblyTitle("PrintPulse")]
[assembly: AssemblyDescription("Open the PrintPulse printer workspace")]
[assembly: AssemblyProduct("PrintPulse AI")]
[assembly: AssemblyVersion("1.2.1.0")]
[assembly: AssemblyFileVersion("1.2.1.0")]

internal static class PrintPulse
{
    private const string Hosted = "https://printpulse.jamieblair.co.uk/";
    private const string Local = "http://127.0.0.1:8786/";

    [DataContract]
    private sealed class CollectorStatus
    {
        [DataMember(Name = "workspace_url")]
        public string Workspace { get; set; }
        [DataMember(Name = "workspace_ready")]
        public bool Ready { get; set; }
    }

    private static string WorkspaceUrl()
    {
        string home = Environment.GetEnvironmentVariable("PRINTPULSE_HOME");
        if (String.IsNullOrEmpty(home))
            home = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "PrintPulseAI");
        if (!File.Exists(Path.Combine(home, "collector.dpapi")))
            return Hosted;

        // The paired PC owns initial account setup. Read only its loopback status.
        var request = (HttpWebRequest)WebRequest.Create(Local + "api/account/status");
        request.Proxy = null;
        request.AllowAutoRedirect = false;
        request.Timeout = 1200;
        request.ReadWriteTimeout = 1200;
        try
        {
            using (var response = request.GetResponse())
            using (var stream = response.GetResponseStream())
            {
                var reader = new DataContractJsonSerializer(typeof(CollectorStatus));
                var status = (CollectorStatus)reader.ReadObject(stream);
                if (status != null && !String.IsNullOrEmpty(status.Workspace))
                {
                    if (status.Ready && String.Equals(status.Workspace.TrimEnd('/') + "/", Hosted, StringComparison.OrdinalIgnoreCase))
                        return Hosted;
                    return Local;
                }
            }
        }
        catch (WebException) { }
        catch (IOException) { }
        catch (SerializationException) { }
        return Hosted;
    }

    [STAThread]
    private static int Main()
    {
        string url = WorkspaceUrl();
        foreach (var folder in new[] { Environment.SpecialFolder.ProgramFilesX86, Environment.SpecialFolder.ProgramFiles, Environment.SpecialFolder.LocalApplicationData })
        {
            string edge = Path.Combine(Environment.GetFolderPath(folder), @"Microsoft\Edge\Application\msedge.exe");
            if (!File.Exists(edge))
                continue;
            try
            {
                Process.Start(new ProcessStartInfo(edge, "--app=" + url) { UseShellExecute = false });
                return 0;
            }
            catch (Win32Exception) { }
        }
        try
        {
            Process.Start(new ProcessStartInfo(url) { UseShellExecute = true });
            return 0;
        }
        catch (Win32Exception)
        {
            MessageBox.Show("Open this address in your browser:\n\n" + url, "PrintPulse", MessageBoxButtons.OK, MessageBoxIcon.Information);
            return 1;
        }
    }
}
