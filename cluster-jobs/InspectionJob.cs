using System;
using System.ComponentModel;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.IO;
using Microsoft.Win32.SafeHandles;

// The pipe is owned by Node. EOF (including Node crashing) ends this host even
// while PowerShell is blocked hashing a large file. OS handle close then kills
// every job member; Node confirms host exit instead of requiring a receipt.
public static class InspectionHost {
    [DllImport("kernel32.dll")] static extern IntPtr GetCurrentProcess();
    [DllImport("kernel32.dll")] static extern IntPtr GetStdHandle(int kind);
    [DllImport("kernel32.dll", SetLastError=true)] static extern bool TerminateProcess(IntPtr process,uint code);
    [DllImport("kernel32.dll", SetLastError=true)] static extern bool PeekNamedPipe(IntPtr pipe,IntPtr buffer,uint size,IntPtr read,IntPtr available,IntPtr remaining);
    public static void RequireParentInput() {
        if(!PeekNamedPipe(GetStdHandle(-10),IntPtr.Zero,0,IntPtr.Zero,IntPtr.Zero,IntPtr.Zero)) {
            int error=Marshal.GetLastWin32Error();
            if(error==109 || error==232 || error==233) throw new OperationCanceledException("Transport parent already closed its control pipe.");
            throw new Win32Exception(error);
        }
    }
    public static void WatchParentInput() {
        var input=Console.OpenStandardInput();
        var watcher=new Thread(() => {
            try { while(input.ReadByte()!=-1) {} } catch { }
            // PS 5.1 can spend seconds in Environment.Exit before closing OS
            // handles. Terminate this owned host immediately: KILL_ON_JOB_CLOSE
            // then stops the job tree without that CLR shutdown delay.
            if(!TerminateProcess(GetCurrentProcess(),1)) Environment.Exit(1);
        });
        watcher.IsBackground=true;
        watcher.Start();
    }
}

// No breakaway flags: Windows keeps all descendants (including orphaned MPI
// children) in this job. No parent-PID inference or process-name matching.
// Windows jobs do not contain detached Linux descendants inside WSL (setsid /
// start_new_session). Current transport requests do not daemonize; the separate
// persistent SSH ControlMaster startup path stays outside these request jobs.
public sealed class InspectionJob : IDisposable {
    IntPtr job;
    IntPtr root;
    bool unconfirmedLaunch;
    [StructLayout(LayoutKind.Sequential)] struct IO { public ulong a,b,c,d,e,f; }
    [StructLayout(LayoutKind.Sequential)] struct Basic {
        public long a,b; public uint flags; public UIntPtr min,max;
        public uint active; public UIntPtr affinity; public uint priority,scheduling;
    }
    [StructLayout(LayoutKind.Sequential)] struct Extended {
        public Basic basic; public IO io; public UIntPtr processMemory,jobMemory,peakProcess,peakJob;
    }
    [StructLayout(LayoutKind.Sequential)] struct Accounting {
        public long a,b,c,d; public uint faults,total,active,terminated;
    }
    [StructLayout(LayoutKind.Sequential, CharSet=CharSet.Unicode)] struct Startup {
        public uint cb; public string reserved,desktop,title;
        public uint x,y,w,h,xc,yc,fill,flags; public ushort show,reserved2;
        public IntPtr data,input,output,error;
    }
    [StructLayout(LayoutKind.Sequential)] struct ProcessInfo { public IntPtr process,thread; public uint pid,tid; }
    [StructLayout(LayoutKind.Sequential)] struct StartupEx { public Startup startup; public IntPtr attributes; }
    [DllImport("kernel32.dll", SetLastError=true)] static extern IntPtr CreateJobObject(IntPtr attributes,string name);
    [DllImport("kernel32.dll", SetLastError=true)] static extern bool SetInformationJobObject(IntPtr job,int kind,ref Extended info,uint size);
    [DllImport("kernel32.dll", SetLastError=true)] static extern bool QueryInformationJobObject(IntPtr job,int kind,ref Accounting info,uint size,IntPtr length);
    [DllImport("kernel32.dll", SetLastError=true)] static extern bool QueryInformationJobObject(IntPtr job,int kind,ref Extended info,uint size,IntPtr length);
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)] static extern bool CreateProcess(string app,StringBuilder command,IntPtr pa,IntPtr ta,bool inherit,uint flags,IntPtr env,string cwd,ref Startup startup,out ProcessInfo info);
    [DllImport("kernel32.dll", EntryPoint="CreateProcessW", CharSet=CharSet.Unicode, SetLastError=true)] static extern bool CreateProcessExtended(string app,StringBuilder command,IntPtr pa,IntPtr ta,bool inherit,uint flags,IntPtr env,string cwd,ref StartupEx startup,out ProcessInfo info);
    [DllImport("kernel32.dll", SetLastError=true)] static extern bool InitializeProcThreadAttributeList(IntPtr list,int count,uint flags,ref IntPtr size);
    [DllImport("kernel32.dll", SetLastError=true)] static extern bool UpdateProcThreadAttribute(IntPtr list,uint flags,IntPtr attribute,IntPtr value,IntPtr size,IntPtr previous,IntPtr returned);
    [DllImport("kernel32.dll")] static extern void DeleteProcThreadAttributeList(IntPtr list);
    [DllImport("kernel32.dll", SetLastError=true)] static extern bool AssignProcessToJobObject(IntPtr job,IntPtr process);
    [DllImport("kernel32.dll", SetLastError=true)] static extern uint ResumeThread(IntPtr thread);
    [DllImport("kernel32.dll", SetLastError=true)] static extern bool TerminateProcess(IntPtr process,uint code);
    [DllImport("kernel32.dll", SetLastError=true)] static extern bool TerminateJobObject(IntPtr job,uint code);
    [DllImport("kernel32.dll", SetLastError=true)] static extern bool GetExitCodeProcess(IntPtr process,out uint code);
    [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr handle);
    [DllImport("kernel32.dll", SetLastError=true)] static extern uint WaitForSingleObject(IntPtr handle,uint milliseconds);
    [StructLayout(LayoutKind.Sequential)] struct Security { public int size; public IntPtr descriptor; public int inherit; }
    [DllImport("kernel32.dll", SetLastError=true)] static extern bool CreatePipe(out IntPtr read,out IntPtr write,ref Security attributes,uint size);
    [DllImport("kernel32.dll", SetLastError=true)] static extern bool SetHandleInformation(IntPtr handle,uint mask,uint flags);
    [DllImport("kernel32.dll")] static extern IntPtr GetStdHandle(int kind);
    [DllImport("kernel32.dll")] static extern IntPtr GetCurrentProcess();
    [DllImport("kernel32.dll", SetLastError=true)] static extern bool DuplicateHandle(IntPtr sourceProcess,IntPtr source,IntPtr targetProcess,out IntPtr target,uint access,bool inherit,uint options);
    static void Check(bool okay) { if(!okay) throw new Win32Exception(Marshal.GetLastWin32Error()); }
    void RequireJob() { if(job==IntPtr.Zero) throw new ObjectDisposedException("InspectionJob"); }
    public InspectionJob() {
        job=CreateJobObject(IntPtr.Zero,null);
        Check(job!=IntPtr.Zero);
        var limits=new Extended(); limits.basic.flags=0x2000; // KILL_ON_JOB_CLOSE only
        try { Check(SetInformationJobObject(job,9,ref limits,(uint)Marshal.SizeOf(limits))); }
        catch { CloseHandle(job); job=IntPtr.Zero; throw; }
    }
    public void Start(string executable,string arguments,string cwd) {
        Start(executable,arguments,cwd,IntPtr.Zero,IntPtr.Zero,IntPtr.Zero);
    }
    // Transport data gets its own stdin pipe. The host's stdin remains a
    // lifetime/control pipe, so normal input EOF does not cancel the job.
    public void StartTransport(string executable,string arguments,string cwd,byte[] input) {
        IntPtr read=IntPtr.Zero,write=IntPtr.Zero,output=IntPtr.Zero,error=IntPtr.Zero;
        try {
            var security=new Security(); security.size=Marshal.SizeOf(security); security.inherit=1;
            Check(CreatePipe(out read,out write,ref security,0));
            Check(SetHandleInformation(write,1,0));
            var self=GetCurrentProcess();
            Check(DuplicateHandle(self,GetStdHandle(-11),self,out output,0,true,2));
            Check(DuplicateHandle(self,GetStdHandle(-12),self,out error,0,true,2));
            Start(executable,arguments,cwd,read,output,error);
            var stream=new FileStream(new SafeFileHandle(write,true),FileAccess.Write);
            write=IntPtr.Zero; // ownership moved to the writer
            var writer=new Thread(() => {
                try { using(stream) { stream.Write(input,0,input.Length); } } catch(IOException) {}
            });
            writer.IsBackground=true; writer.Start();
        } finally {
            foreach(var handle in new[] {read,write,output,error}) if(handle!=IntPtr.Zero) CloseHandle(handle);
        }
    }
    static ProcessInfo CreateRedirected(string executable,StringBuilder command,string cwd,Startup startup) {
        IntPtr size=IntPtr.Zero,list=IntPtr.Zero,handles=IntPtr.Zero;
        bool initialized=false;
        try {
            InitializeProcThreadAttributeList(IntPtr.Zero,1,0,ref size);
            if(size==IntPtr.Zero) throw new Win32Exception(Marshal.GetLastWin32Error());
            list=Marshal.AllocHGlobal(size);
            Check(InitializeProcThreadAttributeList(list,1,0,ref size)); initialized=true;
            handles=Marshal.AllocHGlobal(3*IntPtr.Size);
            Marshal.Copy(new[] {startup.input,startup.output,startup.error},0,handles,3);
            // Only these three pipe handles may cross into the transport. In
            // particular, never inherit the host's lifetime/control pipe.
            Check(UpdateProcThreadAttribute(list,0,new IntPtr(0x20002),handles,new IntPtr(3*IntPtr.Size),IntPtr.Zero,IntPtr.Zero));
            var extended=new StartupEx(); extended.startup=startup;
            extended.startup.cb=(uint)Marshal.SizeOf(extended); extended.attributes=list;
            ProcessInfo info;
            Check(CreateProcessExtended(executable,command,IntPtr.Zero,IntPtr.Zero,true,
                0x4 | 0x08000000 | 0x80000,IntPtr.Zero,cwd,ref extended,out info));
            return info;
        } finally {
            if(initialized) DeleteProcThreadAttributeList(list);
            if(handles!=IntPtr.Zero) Marshal.FreeHGlobal(handles);
            if(list!=IntPtr.Zero) Marshal.FreeHGlobal(list);
        }
    }
    void Start(string executable,string arguments,string cwd,IntPtr input,IntPtr output,IntPtr error) {
        RequireJob();
        if(root!=IntPtr.Zero) throw new InvalidOperationException("Job already started.");
        var startup=new Startup(); startup.cb=(uint)Marshal.SizeOf(startup);
        bool redirected=input!=IntPtr.Zero;
        if(redirected) { startup.flags=0x100; startup.input=input; startup.output=output; startup.error=error; }
        if(redirected) InspectionHost.RequireParentInput();
        ProcessInfo info;
        var command=new StringBuilder("\""+executable+"\" "+arguments);
        if(redirected) info=CreateRedirected(executable,command,cwd,startup);
        else Check(CreateProcess(executable,command,IntPtr.Zero,IntPtr.Zero,false,
            0x4 | 0x08000000,IntPtr.Zero,cwd,ref startup,out info)); // suspended, no window
        try {
            // Fail closed if nesting/assignment is unsupported. The suspended
            // process cannot spawn children before job membership is established.
            Check(AssignProcessToJobObject(job,info.process));
            // A stop during compilation/lookup or suspended launch must not
            // execute the request before WatchParentInput starts watching.
            if(redirected) InspectionHost.RequireParentInput();
            Check(ResumeThread(info.thread)!=0xffffffff);
            root=info.process;
        } catch {
            // Even an assignment failure must confirm that the suspended process
            // stopped before returning the launch failure.
            unconfirmedLaunch=true;
            if(TerminateProcess(info.process,1) && WaitForSingleObject(info.process,5000)==0) unconfirmedLaunch=false;
            CloseHandle(info.process); throw;
        }
        finally { CloseHandle(info.thread); }
    }
    // PowerShell 5.1 suppresses property-getter exceptions as null. Methods
    // preserve query failures so neither stop proof nor memory guards fail open.
    public bool IsRunning() {
        RequireJob();
        if(unconfirmedLaunch) throw new InvalidOperationException("Suspended launch termination is unconfirmed.");
        var info=new Accounting(); Check(QueryInformationJobObject(job,1,ref info,(uint)Marshal.SizeOf(info),IntPtr.Zero)); return info.active!=0;
    }
    public double GetPeakGiB() {
        RequireJob();
        var info=new Extended(); Check(QueryInformationJobObject(job,9,ref info,(uint)Marshal.SizeOf(info),IntPtr.Zero)); return info.peakJob.ToUInt64()/1073741824.0;
    }
    public uint GetExitCode() {
        RequireJob();
        if(root==IntPtr.Zero) throw new InvalidOperationException("Job has not started.");
        uint code; Check(GetExitCodeProcess(root,out code)); return code;
    }
    public bool RootHasExited() {
        RequireJob();
        if(root==IntPtr.Zero) throw new InvalidOperationException("Job has not started.");
        uint result=WaitForSingleObject(root,0);
        if(result==0xffffffff) throw new Win32Exception(Marshal.GetLastWin32Error());
        return result==0;
    }
    public void Stop() { RequireJob(); Check(TerminateJobObject(job,1)); }
    public void Dispose() {
        if(job!=IntPtr.Zero) { CloseHandle(job); job=IntPtr.Zero; }
        if(root!=IntPtr.Zero) { CloseHandle(root); root=IntPtr.Zero; }
    }
}
