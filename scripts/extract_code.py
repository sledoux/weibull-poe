"""Pull the longest PoB export code from a text/jsonl file and decode it to XML."""
import re,sys,zlib,base64
src,out=sys.argv[1:3]
t=open(src,encoding='utf8').read()
for c in sorted(set(re.findall(r'eN[A-Za-z0-9_-]{2000,}={0,2}',t)),key=len,reverse=True):
    try: x=zlib.decompress(base64.urlsafe_b64decode(c.rstrip('=')+'='*(-len(c.rstrip('='))%4)))
    except Exception as e: print('candidate',len(c),'failed',e); continue
    open(out,'wb').write(x); open(out.replace('.xml','.code.txt'),'w').write(c); print('ok',len(c),len(x)); break
else: sys.exit('no decodable code')
