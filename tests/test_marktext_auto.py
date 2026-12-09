import importlib.util
import json
import os
from pathlib import Path
import stat
import struct
import tempfile
import unittest
from unittest.mock import patch
import zipfile
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'builder'))
import marktext_auto as m


def fake_pe(path, machine=0x8664):
    b=bytearray(256); b[:2]=b'MZ'; struct.pack_into('<I',b,60,128); b[128:132]=b'PE\0\0'; struct.pack_into('<H',b,132,machine); path.write_bytes(b)

class Tests(unittest.TestCase):
    def test_stable(self): self.assertEqual(m.version('v0.24.0'),'0.24.0')
    def test_prerelease(self):
        with self.assertRaises(ValueError): m.version('v0.24.0-rc.1')
    def test_numeric_limits(self):
        for v in ('0.65536.0','0.01.2','0.24','v0.24.0\nfoo'):
            with self.assertRaises(ValueError): m.version(v)
    def test_release_flags(self):
        for field in ('draft','prerelease'):
            with self.assertRaises(ValueError): m.release_version({'tag_name':'v0.24.0',field:True})
    def test_names_both(self):
        tag,z,p=m.names('0.24.0','both','r2'); self.assertEqual(tag,'portable-v0.24.0-marktext-x64-both-r2'); self.assertEqual(z,'MarkTextPortable-v0.24.0-win64.zip'); self.assertEqual(p,['MarkTextPortable_0.24.0.0_custom-nsis-r2.paf.exe','MarkTextPortable_0.24.0.0_official-r2.paf.exe'])
    def test_single_engine(self):
        self.assertEqual(len(m.names('0.24.0','official','r1')[2]),1)
    def test_bad_revision(self):
        with self.assertRaises(ValueError): m.names('0.24.0','both','r0')
    def test_bad_engine(self):
        with self.assertRaises(ValueError): m.names('0.24.0','unknown','r1')
    def test_tag_collision(self): self.assertEqual(m.release_state(None,{'ref':'tag'},[]),'conflict')
    def test_new(self): self.assertEqual(m.release_state(None,None,['a']),'new')
    def test_complete(self): self.assertEqual(m.release_state({'body':'<!-- portable-release-publisher:managed:v2 -->','assets':[{'name':'a','state':'uploaded','size':1}]},True,['a']),'complete')
    def test_incomplete(self): self.assertEqual(m.release_state({'body':'<!-- portable-release-publisher:managed:v2 -->','assets':[]},True,['a']),'conflict')
    def test_unmanaged(self): self.assertEqual(m.release_state({'assets':[{'name':'a','state':'uploaded','size':1}]},True,['a']),'conflict')
    def test_annotated_tag(self):
        with patch.object(m,'api',side_effect=[{'object':{'type':'tag','sha':'a'*40}},{'object':{'type':'commit','sha':'b'*40}}]): self.assertEqual(m.resolve_commit('v0.24.0'),'b'*40)
    def test_lightweight_tag(self):
        with patch.object(m,'api',return_value={'object':{'type':'commit','sha':'a'*40}}): self.assertEqual(m.resolve_commit('v0.24.0'),'a'*40)
    def test_toolchain(self):
        with tempfile.TemporaryDirectory() as t:
            r=Path(t); (r/'packages/desktop').mkdir(parents=True); (r/'.github/workflows').mkdir(parents=True); (r/'scripts').mkdir()
            manifest={'version':'0.24.0','packageManager':'pnpm@10.33.4','engines':{'node':'>=22.12.0'},'devDependencies':{'electron':'~45.0.0'},'scripts':{'build:win:x64':'build'}}
            (r/'package.json').write_text(json.dumps(manifest)); (r/'packages/desktop/package.json').write_text(json.dumps(manifest)); (r/'.github/workflows/release.yml').write_text("          node-version: '24.14.1'\n"); (r/'pnpm-lock.yaml').touch(); (r/'scripts/postinstall.ts').touch()
            self.assertEqual(m.toolchain(r,'0.24.0'),('24.14.1','10.33.4','>=22.12.0','~45.0.0'))
            with self.assertRaises(ValueError): m.toolchain(r,'0.23.0')
    def test_safe_zip(self):
        with tempfile.TemporaryDirectory() as t:
            r=Path(t); z=r/'a.zip'
            with zipfile.ZipFile(z,'w') as f: f.writestr('App-Binary/file.txt','ok')
            m.safe_extract(z,r/'out'); self.assertEqual((r/'out/App-Binary/file.txt').read_text(),'ok')
    def test_bad_zip(self):
        for name in ('../escape','C:/escape','App-Binary\\bad','/absolute'):
            with tempfile.TemporaryDirectory() as t:
                r=Path(t); z=r/'a.zip'
                with zipfile.ZipFile(z,'w') as f: f.writestr(name,'bad')
                with self.assertRaises(ValueError): m.safe_extract(z,r/'out')
    def test_duplicate_case(self):
        with tempfile.TemporaryDirectory() as t:
            r=Path(t); z=r/'a.zip'
            with zipfile.ZipFile(z,'w') as f: f.writestr('a.txt','a'); f.writestr('A.txt','b')
            with self.assertRaises(ValueError): m.safe_extract(z,r/'out')
    def test_symlink(self):
        with tempfile.TemporaryDirectory() as t:
            r=Path(t); z=r/'a.zip'; i=zipfile.ZipInfo('link'); i.create_system=3; i.external_attr=(stat.S_IFLNK|0o777)<<16
            with zipfile.ZipFile(z,'w') as f: f.writestr(i,'target')
            with self.assertRaises(ValueError): m.safe_extract(z,r/'out')
    def test_pe(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/'a.exe'; fake_pe(p); self.assertEqual(m.pe_machine(p),0x8664); fake_pe(p,0xaa64); self.assertEqual(m.pe_machine(p),0xaa64)
    def test_package_and_private_data(self):
        with tempfile.TemporaryDirectory() as t:
            r=Path(t); stage=r/'MarkTextPortable'; (stage/'Data/marktext-user-data').mkdir(parents=True); fake_pe(stage/'MarkTextPortable.exe'); (stage/'help.html').write_text('help')
            m.zip_stage(stage,r/'out.zip')
            with zipfile.ZipFile(r/'out.zip') as z: self.assertIn('MarkTextPortable/Data/marktext-user-data/',z.namelist())
            (stage/'Data/marktext-user-data/settings.json').write_text('{}')
            with self.assertRaises(ValueError): m.zip_stage(stage,r/'private.zip')

    def test_full_assembly(self):
        with tempfile.TemporaryDirectory() as t:
            r=Path(t); source=r/'source'; static=source/'packages/desktop/static'; static.mkdir(parents=True); (static/'icon.ico').write_bytes(b'\x00\x00\x01\x00fixture')
            electron=source/'packages/desktop/node_modules/electron'; electron.mkdir(parents=True); (electron/'package.json').write_text('{"version":"45.0.1"}')
            (source/'LICENSE').write_text('MIT fixture'); (source/'pnpm-lock.yaml').write_text('lock fixture')
            exe=r/'marktext.exe'; fake_pe(exe); z=r/'binary.zip'
            with zipfile.ZipFile(z,'w') as f:
                f.write(exe,'App-Binary/marktext.exe'); f.writestr('App-Binary/resources/app.asar','fixture')
            stage=r/'stage/MarkTextPortable'
            with patch.object(m,'toolchain',return_value=('24.14.1','10.33.4','>=22.12.0','~45.0.0')),patch.object(m.subprocess,'run'):
                m.assemble(source,z,stage,'0.24.0','a'*40,'r1')
            self.assertTrue((stage/'App/MarkText/marktext.exe').is_file()); self.assertTrue((stage/'Data/marktext-user-data').is_dir())
            self.assertFalse((stage/'App/MarkText/marktext-user-data').exists()); self.assertTrue((stage/'help.html').is_file()); self.assertTrue((stage/'Other/help.html').is_file())
            self.assertIn('PackageVersion=0.24.0.0',(stage/'App/AppInfo/appinfo.ini').read_text()); self.assertEqual(json.loads((stage/'Other/UPSTREAM.json').read_text())['electron_resolved'],'45.0.1')

    def test_logged_path_regression(self):
        rel=r'App\MarkText\resources\app.asar.unpacked\node_modules\ced\build\vendor\compact_enc_det\Release\obj\compact_enc_det\compact_enc_det.lib.recipe'
        old=m.compiler_paths(r'D:\a\MarkText-Portable-Builder\MarkText-Portable-Builder\stage\MarkTextPortable',r'D:\a\MarkText-Portable-Builder\MarkText-Portable-Builder\release',rel,'official')
        new=m.compiler_paths(r'D:\mt12345678\MarkTextPortable',r'D:\mt12345678\o',rel,'official')
        self.assertEqual(list(map(m.path_units,old)),[258,277]); self.assertEqual(max(map(m.path_units,new)),228)
        self.assertLess(max(map(m.path_units,new)),260)

    def test_short_stage_preserves_native_files(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t); stage=root/'MarkTextPortable'; stage.mkdir(); fake_pe(stage/'MarkTextPortable.exe')
            native=stage/'App/MarkText/resources/app.asar.unpacked/node_modules/ced/build/Release'; native.mkdir(parents=True)
            (native/'ced.node').write_bytes(b'native'); (native/'example.lib.recipe').write_bytes(b'recipe')
            (stage/'Data/marktext-user-data').mkdir(parents=True)
            src,dest=m.short_stage(stage,'both',root)
            self.assertEqual(src.name,'MarkTextPortable'); self.assertTrue(dest.is_dir())
            self.assertEqual((src/native.relative_to(stage)/'ced.node').read_bytes(),b'native')
            self.assertEqual((src/native.relative_to(stage)/'example.lib.recipe').read_bytes(),b'recipe')
            self.assertTrue((src/'Data/marktext-user-data').is_dir())
            self.assertTrue((native/'example.lib.recipe').is_file())

    def test_preflight_rejects_overbudget_path(self):
        with tempfile.TemporaryDirectory() as t:
            stage=Path(t); (stage/('a'*200)).write_text('retain')
            with self.assertRaisesRegex(ValueError,'NSIS_PATH_BUDGET'):
                m.preflight_paths(stage,r'D:\mt12345678\MarkTextPortable',r'D:\mt12345678\o','both')
            self.assertTrue((stage/('a'*200)).is_file())

    def test_short_stage_rejects_private_data(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t); stage=root/'MarkTextPortable'; (stage/'Data').mkdir(parents=True); fake_pe(stage/'MarkTextPortable.exe')
            (stage/'Data/settings.json').write_text('{}')
            with self.assertRaisesRegex(ValueError,'private Data'): m.short_stage(stage,'official',root)
            self.assertEqual(list(root.iterdir()),[stage])

    def test_short_path_engine_branches(self):
        self.assertEqual(len(m.compiler_paths(r'D:\mt\MarkTextPortable',r'D:\mt\o','App/file','custom-nsis')),1)
        self.assertEqual(len(m.compiler_paths(r'D:\mt\MarkTextPortable',r'D:\mt\o','App/file','both')),3)
        self.assertEqual(m.path_units('a\U0001f600'),3)

    def test_workflow_short_outputs_and_pins(self):
        workflow=(Path(__file__).resolve().parents[1]/'.github/workflows/build-marktext-autolatest.yml').read_text()
        for part in ('source-dir: ${{ steps.short.outputs.source }}','output-dir: ${{ steps.short.outputs.dest }}','vhick/Portable-Package-Builder@v1.1.1','vhick/portable-release-publisher@v1.1.1','Copied installer hash mismatch'):
            self.assertIn(part,workflow)

if __name__=='__main__': unittest.main()
