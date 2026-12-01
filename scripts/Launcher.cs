using System;
using System.Diagnostics;
using System.IO;

internal static class Launcher
{
    private static int Main(string[] args)
    {
        try
        {
            if (args.Length == 1 && args[0] == "--version")
            {
                Console.WriteLine("Knowledge Assistant Launcher 1.0");
                return 0;
            }

            bool configure = args.Length == 1 && args[0] == "-Configure";
            if (args.Length != 0 && !configure)
                throw new ArgumentException("Usage: KnowledgeAssistant.exe [-Configure]");

            string root = AppDomain.CurrentDomain.BaseDirectory;
            string script = Path.Combine(root, "scripts", "start.ps1");
            if (!File.Exists(script))
                throw new FileNotFoundException("Keep KnowledgeAssistant.exe in the repository root.", script);

            string powershell = Path.Combine(Environment.SystemDirectory,
                "WindowsPowerShell", "v1.0", "powershell.exe");
            var start = new ProcessStartInfo
            {
                FileName = powershell,
                Arguments = "-NoProfile -ExecutionPolicy Bypass -File \"" + script + "\"" +
                    (configure ? " -Configure" : ""),
                WorkingDirectory = root,
                UseShellExecute = false,
                CreateNoWindow = false
            };

            // PowerShell and Uvicorn receive Ctrl+C in the shared console.
            // Keep the wrapper alive until the startup script finishes.
            Console.CancelKeyPress += delegate(object sender, ConsoleCancelEventArgs e)
            {
                e.Cancel = true;
            };
            using (Process child = Process.Start(start))
            {
                child.WaitForExit();
                if (child.ExitCode != 0)
                    Pause();
                return child.ExitCode;
            }
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine(ex.Message);
            Pause();
            return 1;
        }
    }

    private static void Pause()
    {
        if (!Console.IsInputRedirected)
        {
            Console.WriteLine("Press Enter to close.");
            Console.ReadLine();
        }
    }
}
