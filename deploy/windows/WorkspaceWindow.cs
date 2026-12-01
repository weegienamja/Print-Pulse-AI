using System;
using System.Diagnostics;
using System.Windows.Media.Imaging;
using System.IO;
using Path = System.Windows.Shapes.Path;
using System.Runtime.InteropServices;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Interop;
using System.Windows.Markup;
using System.Windows.Media;
using System.Windows.Shapes;
using System.Windows.Shell;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.Wpf;
using Microsoft.Win32;

internal sealed class WorkspaceWindow : Window
{
    private readonly Grid surface;
    private readonly WebView2 web;
    private readonly Uri start, remote;
    private bool closing, opening;

    [DllImport("dwmapi.dll")]
    private static extern int DwmSetWindowAttribute(IntPtr hwnd, int attribute, ref int value, int size);

    private T Part<T>(string name) where T : class { return (T)surface.FindName(name); }

    internal WorkspaceWindow()
    {
        Title = "PrintPulse AI";
        WindowStyle = WindowStyle.None;
        WindowStartupLocation = WindowStartupLocation.CenterScreen;
        Width = Math.Min(1240, SystemParameters.WorkArea.Width * .93);
        Height = Math.Min(840, SystemParameters.WorkArea.Height * .92);
        MinWidth = 560;
        MinHeight = 400;
        Background = Brushes.Transparent;
        UseLayoutRounding = true;
        WindowChrome.SetWindowChrome(this, new WindowChrome {
            CaptionHeight = 52, ResizeBorderThickness = new Thickness(6),
            GlassFrameThickness = new Thickness(0), CornerRadius = new CornerRadius(0),
            UseAeroCaptionButtons = false
        });
        using (var xaml = PrintPulse.Resource("Desktop.xaml"))
            surface = (Grid)XamlReader.Load(xaml);
        Content = surface;
        using (var stream = PrintPulse.Resource("Toolpath.png"))
        {
            var artwork = new BitmapImage();
            artwork.BeginInit();
            artwork.CacheOption = BitmapCacheOption.OnLoad;
            artwork.StreamSource = stream;
            artwork.EndInit();
            artwork.Freeze();
            Part<Image>("LayerField").Source = artwork;
        }
        SizeChanged += delegate {
            Part<Image>("LayerField").Clip = new RectangleGeometry(new Rect(0,0,ActualWidth,52));
        };
        Part<Button>("Minimise").Click += delegate { SystemCommands.MinimizeWindow(this); };
        Part<Button>("Maximise").Click += delegate {
            if (WindowState == WindowState.Maximized) SystemCommands.RestoreWindow(this);
            else SystemCommands.MaximizeWindow(this);
        };
        Part<Button>("CloseWindow").Click += delegate { Close(); };
        StateChanged += delegate {
            bool full = WindowState == WindowState.Maximized;
            surface.Margin = full ? SystemParameters.WindowResizeBorderThickness : new Thickness(0);
            var button = Part<Button>("Maximise");
            string action = full ? "Restore" : "Maximise";
            AutomationProperties.SetName(button, action);
            button.ToolTip = action;
            Part<Path>("MaxGlyph").Data = Geometry.Parse(full
                ? "M 6,4 L 8,2 L 16,2 L 16,10 L 14,12 M 2,8 L 5,5 L 12,5 L 12,12 L 10,14 L 2,14 Z"
                : "M 3,6 L 6,3 L 15,3 L 15,12 L 12,15 L 3,15 Z");
        };
        SourceInitialized += delegate { SetMaterial(); };
        SystemParameters.StaticPropertyChanged += SystemAppearanceChanged;
        start = PrintPulse.StartAddress(out remote);
        web = new WebView2 { DefaultBackgroundColor = System.Drawing.Color.Transparent, AllowExternalDrop = false };
        Part<Grid>("ContentHost").Children.Add(web);
        Part<Button>("Retry").Click += async delegate {
            if (web.CoreWebView2 == null) await OpenWorkspace();
            else web.CoreWebView2.Navigate(start.AbsoluteUri);
        };
        Part<Button>("OpenBrowser").Click += delegate { OpenExternal(start); };
        Loaded += async delegate { await OpenWorkspace(); };
        Closed += delegate {
            closing = true;
            SystemParameters.StaticPropertyChanged -= SystemAppearanceChanged;
            web.Dispose();
        };
    }

    private void SystemAppearanceChanged(object sender, System.ComponentModel.PropertyChangedEventArgs args)
    {
        if (args.PropertyName == "HighContrast") SetMaterial();
    }

    private void SetMaterial()
    {
        var source = (HwndSource)PresentationSource.FromVisual(this);
        if (source == null) return;
        bool contrast = SystemParameters.HighContrast;
        int backdrop = contrast ? 1 : 3;
        bool acrylic = DwmSetWindowAttribute(source.Handle, 38, ref backdrop, sizeof(int)) == 0 && !contrast;
        source.CompositionTarget.BackgroundColor = contrast ? SystemColors.WindowColor :
            acrylic ? Colors.Transparent : Color.FromRgb(230,241,244);
        Part<Border>("Tint").Visibility = Part<Image>("LayerField").Visibility =
            contrast ? Visibility.Collapsed : Visibility.Visible;
        surface.Resources["CaptionInk"] = contrast ? SystemColors.WindowTextBrush : new SolidColorBrush(Color.FromRgb(23,60,75));
        Brush ink = contrast ? SystemColors.WindowTextBrush : new SolidColorBrush(Color.FromRgb(22,61,75));
        Part<TextBlock>("Brand").Foreground = Part<TextBlock>("StatusText").Foreground = ink;
        Brush accent = contrast ? ink : new SolidColorBrush(Color.FromRgb(20,123,135));
        Part<System.Windows.Documents.Run>("BrandSuffix").Foreground = accent;
        Part<Path>("MarkTop").Fill = Part<Path>("MarkLayers").Stroke = accent;
        surface.Resources["CaptionHover"] = contrast ? SystemColors.HighlightBrush : new SolidColorBrush(Color.FromArgb(191,255,255,255));
        if (contrast)
            surface.Resources["CaptionHoverInk"] = SystemColors.HighlightTextBrush;
        else
            surface.Resources["CaptionHoverInk"] = ink;
        Part<Border>("ControlPlate").Background = contrast ? SystemColors.WindowBrush : new SolidColorBrush(Color.FromArgb(64,249,255,255));
        Part<Border>("ControlPlate").BorderBrush = contrast ? SystemColors.WindowTextBrush : new SolidColorBrush(Color.FromArgb(124,255,255,255));
        Part<Border>("TitlePlate").Background = contrast ? SystemColors.WindowBrush : new SolidColorBrush(Color.FromArgb(48,255,255,255));
    }

    private bool WorkspaceAddress(Uri uri)
    {
        return uri != null && uri.IsAbsoluteUri && uri.UserInfo.Length == 0 &&
            (String.Equals(uri.GetLeftPart(UriPartial.Authority), remote.GetLeftPart(UriPartial.Authority), StringComparison.OrdinalIgnoreCase)
            || (start.IsLoopback && uri.GetLeftPart(UriPartial.Authority) == new Uri(PrintPulse.Local).GetLeftPart(UriPartial.Authority)));
    }

    private static void OpenExternal(Uri uri)
    {
        if (uri == null || (uri.Scheme != "https" && uri.Scheme != "http") || uri.UserInfo.Length != 0) return;
        try { Process.Start(new ProcessStartInfo(uri.AbsoluteUri) { UseShellExecute = true }); }
        catch (System.ComponentModel.Win32Exception) { MessageBox.Show("Open this address in a browser:\n\n"+uri.AbsoluteUri, "PrintPulse"); }
    }

    private async System.Threading.Tasks.Task OpenWorkspace()
    {
        if (opening) return;
        opening = true;
        try
        {
            var env = await CoreWebView2Environment.CreateAsync(null,
                System.IO.Path.Combine(PrintPulse.DesktopHome,"browser"));
            if (closing) return;
            await web.EnsureCoreWebView2Async(env);
            if (closing) return;
            var core = web.CoreWebView2;
            core.Settings.AreHostObjectsAllowed = false;
            core.Settings.IsWebMessageEnabled = false;
            core.Settings.IsStatusBarEnabled = false;
            core.Settings.IsBuiltInErrorPageEnabled = false;
            core.NavigationStarting += delegate(object sender, CoreWebView2NavigationStartingEventArgs args) {
                Uri uri;
                if (Uri.TryCreate(args.Uri, UriKind.Absolute, out uri) && WorkspaceAddress(uri))
                {
                    web.Visibility = Visibility.Visible;
                    return;
                }
                args.Cancel = true;
                if (args.IsUserInitiated) OpenExternal(uri);
            };
            core.NewWindowRequested += delegate(object sender, CoreWebView2NewWindowRequestedEventArgs args) {
                args.Handled = true;
                Uri uri;
                if (args.IsUserInitiated && Uri.TryCreate(args.Uri, UriKind.Absolute, out uri)) OpenExternal(uri);
            };
            core.NavigationCompleted += delegate(object sender, CoreWebView2NavigationCompletedEventArgs args) {
                if (closing) return;
                if (args.IsSuccess)
                {
                    Part<StackPanel>("Recovery").Visibility = Visibility.Collapsed;
                    web.Visibility = Visibility.Visible;
                }
                else if (args.WebErrorStatus != CoreWebView2WebErrorStatus.OperationCanceled)
                    ShowError("The workspace could not be reached. Check your connection and try again.");
            };
            core.DownloadStarting += delegate(object sender, CoreWebView2DownloadStartingEventArgs args) {
                var deferral = args.GetDeferral();
                args.Handled = true;
                Dispatcher.BeginInvoke(new Action(delegate {
                    try
                    {
                        if (closing) { args.Cancel = true; return; }
                        var dialog = new SaveFileDialog { FileName = System.IO.Path.GetFileName(args.ResultFilePath) };
                        if (dialog.ShowDialog(this) == true) args.ResultFilePath = dialog.FileName;
                        else args.Cancel = true;
                    }
                    finally { deferral.Complete(); }
                }));
            };
            string css;
            using (var reader = new StreamReader(PrintPulse.Resource("Desktop.css"))) css = reader.ReadToEnd();
            using (var art = PrintPulse.Resource("Toolpath.png"))
            using (var buffer = new MemoryStream())
            {
                art.CopyTo(buffer);
                css = css.Replace("TOOLPATH_PNG", Convert.ToBase64String(buffer.ToArray()));
            }
            var json = new JavaScriptSerializer();
            string script = "if (window === top && " + json.Serialize(new[] { start.GetLeftPart(UriPartial.Authority), remote.GetLeftPart(UriPartial.Authority) }) +
                ".includes(location.origin)) { const apply=()=>{if(!document.head)return false;" +
                "const s=document.createElement('style');s.textContent="+json.Serialize(css)+";document.head.append(s);return true;};" +
                "if(!apply()){const o=new MutationObserver(()=>{if(apply())o.disconnect()});o.observe(document,{subtree:true,childList:true});} }";
            await core.AddScriptToExecuteOnDocumentCreatedAsync(script);
            if (!closing) core.Navigate(start.AbsoluteUri);
        }
        catch (Exception error)
        {
            if (!closing) ShowError("PrintPulse could not start the desktop view. " + error.GetBaseException().Message);
        }
        finally { opening = false; }
    }

    private void ShowError(string message)
    {
        web.Visibility = Visibility.Collapsed;
        Part<TextBlock>("StatusText").Text = message;
        Part<StackPanel>("Recovery").Visibility = Visibility.Visible;
        Part<WrapPanel>("RecoveryActions").Visibility = Visibility.Visible;
    }
}
