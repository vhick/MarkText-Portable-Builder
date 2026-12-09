// Native Windows launcher. No installer, no registry writes, no shell execution.
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <shellapi.h>
#include <string>
#include <vector>
#include <stdexcept>
#include <filesystem>
namespace fs = std::filesystem;
static std::wstring quote(const std::wstring& s) {
    std::wstring out=L"\""; size_t slashes=0;
    for(wchar_t c:s) {
        if(c==L'\\') { ++slashes; continue; }
        if(c==L'"') { out.append(slashes*2+1,L'\\'); out+=c; }
        else { out.append(slashes,L'\\'); out+=c; }
        slashes=0;
    }
    out.append(slashes*2,L'\\'); out+=L'"'; return out;
}
int WINAPI wWinMain(HINSTANCE,HINSTANCE,PWSTR,int) {
    try {
        std::vector<wchar_t> path(32768);
        DWORD n=GetModuleFileNameW(nullptr,path.data(),(DWORD)path.size());
        if(!n || n>=path.size()) throw std::runtime_error("launcher path");
        auto root=fs::path(std::wstring(path.data(),n)).parent_path();
        auto exe=root/L"App"/L"MarkText"/L"marktext.exe";
        auto profile=root/L"Data"/L"marktext-user-data";
        if(!fs::is_regular_file(exe)) throw std::runtime_error("application missing");
        fs::create_directories(profile);
        if(fs::exists(exe.parent_path()/L"marktext-user-data")) throw std::runtime_error("conflicting adjacent profile");
        int argc=0; LPWSTR* argv=CommandLineToArgvW(GetCommandLineW(),&argc);
        if(!argv) throw std::runtime_error("arguments");
        std::vector<std::wstring> args; for(int i=1;i<argc;++i) args.emplace_back(argv[i]); LocalFree(argv);
        std::wstring command=quote(exe.wstring())+L" --user-data-dir "+quote(profile.wstring());
        // Permit normal editor switches and filenames; don't allow a second profile or arbitrary Electron switches.
        const std::vector<std::wstring> flags={L"--safe",L"--new-window",L"-n",L"--read-only",L"--disable-gpu",L"--disable-spellcheck",L"--debug",L"--help",L"-h",L"--version",L"--verbose",L"-v"};
        bool filesOnly=false;
        for(const auto& a:args) {
            if(a==L"--"&&!filesOnly){filesOnly=true;command+=L" --";continue;}
            if(!filesOnly && !a.empty() && a[0]==L'-') {
                bool allowed=false; for(const auto& f:flags) if(a==f) allowed=true;
                if(!allowed) throw std::runtime_error("unsupported option");
            }
            command+=L" "+quote(a);
        }
        if(command.size()>=32767) throw std::runtime_error("command line too long");
        std::vector<wchar_t> mutableCmd(command.begin(),command.end()); mutableCmd.push_back(0);
        STARTUPINFOW si{}; si.cb=sizeof(si); PROCESS_INFORMATION pi{};
        // Inherit caller working directory so relative Markdown paths continue to work.
        if(!CreateProcessW(exe.c_str(),mutableCmd.data(),nullptr,nullptr,FALSE,0,nullptr,nullptr,&si,&pi)) throw std::runtime_error("launch failed");
        CloseHandle(pi.hThread); WaitForSingleObject(pi.hProcess,INFINITE); DWORD code=1; GetExitCodeProcess(pi.hProcess,&code); CloseHandle(pi.hProcess); return (int)code;
    } catch (...) {
        MessageBoxW(nullptr,L"Unable to start portable MarkText. Check the application files, Data permissions and command-line options. Use only the portable launcher.",L"MarkText Portable",MB_OK|MB_ICONERROR); return 1;
    }
}
