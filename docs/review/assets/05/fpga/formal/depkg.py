import re,sys,os
src,dst,pkgname=sys.argv[1],sys.argv[2],sys.argv[3]
os.makedirs(dst,exist_ok=True)
pkg=open(os.path.join(src,pkgname+'.sv')).read()
names=re.findall(r'localparam\s+[^=;]*?\b(\w+)\s*=',pkg)
for f in sys.argv[4:]:
    t=open(os.path.join(src,f)).read()
    if 'import '+pkgname+'::*;' in t:
        t=t.replace('import '+pkgname+'::*;','')
        for n in sorted(names,key=len,reverse=True):
            t=re.sub(r'(?<![\w:])%s\b'%n, pkgname+'::'+n, t)
    open(os.path.join(dst,os.path.basename(f)),'w').write(t)
print(names)
