using System;
using System.IO;
using System.Net;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Runtime.Serialization;
using System.Runtime.Serialization.Json;
using System.Security.Cryptography;
using System.Windows;

[assembly: AssemblyTitle("PrintPulse")]
[assembly: AssemblyDescription("PrintPulse desktop printer workspace")]
[assembly: AssemblyProduct("PrintPulse AI")]
[assembly: AssemblyVersion("1.6.1.0")]
[assembly: AssemblyFileVersion("1.6.1.0")]

internal static class PrintPulse
{
    internal const string Hosted = "https://printpulse.jamieblair.co.uk/";
    internal const string Local = "http://127.0.0.1:8786/";
    internal static readonly string DesktopHome = Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "PrintPulseAI", "desktop");

    [DataContract]
    private sealed class CollectorStatus
    {
        [DataMember(Name = "workspace_url")]
        public string Workspace { get; set; }
        [DataMember(Name = "workspace_ready")]
        public bool Ready { get; set; }
    }

    internal static Uri StartAddress(out Uri remote)
    {
        remote = new Uri(Hosted);
        string home = Environment.GetEnvironmentVariable("PRINTPULSE_HOME");
        if (String.IsNullOrEmpty(home)) home = Path.GetDirectoryName(DesktopHome);
        if (!File.Exists(Path.Combine(home, "collector.dpapi"))) return remote;
        var request = (HttpWebRequest)WebRequest.Create(Local + "api/account/status");
        request.Proxy = null;
        request.AllowAutoRedirect = false;
        request.Timeout = request.ReadWriteTimeout = 1200;
        try
        {
            using (var response = request.GetResponse())
            using (var stream = response.GetResponseStream())
            {
                var status = (CollectorStatus)new DataContractJsonSerializer(typeof(CollectorStatus)).ReadObject(stream);
                Uri paired;
                if (status != null && Uri.TryCreate(status.Workspace, UriKind.Absolute, out paired)
                    && paired.Scheme == "https" && paired.UserInfo.Length == 0 && paired.PathAndQuery == "/" && paired.Fragment.Length == 0)
                {
                    remote = paired;
                    return status.Ready ? remote : new Uri(Local);
                }
            }
        }
        catch (WebException) { }
        catch (IOException) { }
        catch (SerializationException) { }
        return remote;
    }

    internal static Stream Resource(string name)
    {
        return typeof(PrintPulse).Assembly.GetManifestResourceStream(name);
    }

    private static string InstallLibraries()
    {
        // The extracted files are identical for every copy of this SDK. Publish each file atomically.
        string path = Path.Combine(DesktopHome, "sdk-1.0.4314.35");
        Directory.CreateDirectory(path);
        foreach (string name in new[] { "Microsoft.Web.WebView2.Core.dll", "Microsoft.Web.WebView2.Wpf.dll", "WebView2Loader.dll", "WebView2-LICENSE.txt", "WebView2-NOTICE.txt" })
        {
            string target = Path.Combine(path, name);
            using (var input = Resource(name))
            using (var hash = SHA256.Create())
            {
                string expected = Convert.ToBase64String(hash.ComputeHash(input));
                if (File.Exists(target))
                {
                    using (var current = File.OpenRead(target))
                        if (Convert.ToBase64String(hash.ComputeHash(current)) == expected) continue;
                }
                input.Position = 0;
                string temp = target + "." + Guid.NewGuid().ToString("N");
                try
                {
                    using (var output = new FileStream(temp, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                        input.CopyTo(output);
                    try { File.Move(temp, target); }
                    catch (IOException)
                    {
                        using (var current = File.OpenRead(target))
                            if (Convert.ToBase64String(hash.ComputeHash(current)) == expected) continue;
                        File.Replace(temp, target, null);
                    }
                }
                finally { File.Delete(temp); }
            }
        }
        return path;
    }

    [STAThread]
    private static int Main()
    {
        try
        {
            string sdk = InstallLibraries();
            AppDomain.CurrentDomain.AssemblyResolve += delegate(object sender, ResolveEventArgs args)
            {
                string name = new AssemblyName(args.Name).Name;
                return name == "Microsoft.Web.WebView2.Core" || name == "Microsoft.Web.WebView2.Wpf"
                    ? Assembly.LoadFrom(Path.Combine(sdk, name + ".dll")) : null;
            };
            return Start(sdk);
        }
        catch (Exception error)
        {
            MessageBox.Show("PrintPulse could not open.\n\n" + error.GetBaseException().Message, "PrintPulse");
            return 1;
        }
    }

    [MethodImpl(MethodImplOptions.NoInlining)]
    private static int Start(string sdk)
    {
        Microsoft.Web.WebView2.Core.CoreWebView2Environment.SetLoaderDllFolderPath(sdk);
        var app = new Application();
        return app.Run(new WorkspaceWindow());
    }
}
