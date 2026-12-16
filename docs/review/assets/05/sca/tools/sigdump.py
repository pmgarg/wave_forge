# Reviewer's omniidl back end: one canonical line per declaration, for comparing two IDL sources.
from omniidl import idlast, idlvisitor, idltype
def T(t):
    t0 = t
    if isinstance(t, idltype.Declared): return "::".join(t.scopedName())
    if isinstance(t, idltype.Sequence): return "sequence<%s>" % T(t.seqType())
    if isinstance(t, idltype.String): return "string"
    if isinstance(t, idltype.Base):
        return {idltype.tk_void:"void", idltype.tk_short:"short", idltype.tk_long:"long", idltype.tk_ushort:"unsigned short", idltype.tk_ulong:"unsigned long",
                idltype.tk_float:"float", idltype.tk_double:"double", idltype.tk_boolean:"boolean", idltype.tk_char:"char", idltype.tk_octet:"octet", idltype.tk_any:"any",
                idltype.tk_longlong:"long long", idltype.tk_ulonglong:"unsigned long long", idltype.tk_objref:"Object"}.get(t.kind(), "base%d" % t.kind())
    return t0.__class__.__name__
D = {0: "in", 1: "out", 2: "inout"}
class V(idlvisitor.AstVisitor):
    def __init__(self): self.out = []
    def visitAST(self, n):
        for d in n.declarations(): d.accept(self)
    def visitModule(self, n):
        for d in n.definitions(): d.accept(self)
    def visitInterface(self, n):
        name = "::".join(n.scopedName())
        self.out.append("interface %s : %s" % (name, ", ".join(sorted("::".join(i.scopedName()) for i in n.inherits()))))
        for c in n.callables():
            if isinstance(c, idlast.Operation):
                self.out.append("op %s::%s %s%s(%s) raises(%s)" % (name, c.identifier(), "oneway " if c.oneway() else "", T(c.returnType()),
                    ", ".join("%s %s %s" % (D[p.direction()], T(p.paramType()), p.identifier()) for p in c.parameters()), ", ".join("::".join(r.scopedName()) for r in c.raises())))
            else:
                for d in c.declarators(): self.out.append("attr %s::%s %s%s" % (name, d.identifier(), "readonly " if c.readonly() else "", T(c.attrType())))
        for d in n.declarations(): d.accept(self)
    def visitException(self, n): self.out.append("exception %s {%s}" % ("::".join(n.scopedName()), "; ".join("%s %s" % (T(m.memberType()), ",".join(d.identifier() for d in m.declarators())) for m in n.members())))
    def visitStruct(self, n): self.out.append("struct %s {%s}" % ("::".join(n.scopedName()), "; ".join("%s %s" % (T(m.memberType()), ",".join(d.identifier() for d in m.declarators())) for m in n.members())))
    def visitEnum(self, n): self.out.append("enum %s {%s}" % ("::".join(n.scopedName()), ", ".join(e.identifier() for e in n.enumerators())))
    def visitTypedef(self, n):
        for d in n.declarators(): self.out.append("typedef %s = %s%s" % ("::".join(d.scopedName()), T(n.aliasType()), "".join("[%d]" % s for s in d.sizes())))
    def visitConst(self, n): self.out.append("const %s = %r" % ("::".join(n.scopedName()), n.value()))
    def visitUnion(self, n): self.out.append("union %s" % "::".join(n.scopedName()))
def run(tree, args):
    v = V(); tree.accept(v)
    for l in sorted(set(v.out)): print(l)
