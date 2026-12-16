"""omniidl back end used by the SCA tests: one canonical line per IDL declaration.

Run as `omniidl -p tests/sca/tools -b wf_idl_decls -I<dir> file.idl`. Two IDL sources declare
the same thing when they produce the same line, so the generated Core Framework IDL can be
compared with a reference copy declaration by declaration (tests/sca/test_sca_reference.py).
Declarations of included files are part of the output.
"""
from omniidl import idlast, idltype, idlvisitor

BASE = {
    idltype.tk_void: "void", idltype.tk_short: "short", idltype.tk_long: "long",
    idltype.tk_ushort: "unsigned short", idltype.tk_ulong: "unsigned long", idltype.tk_float: "float",
    idltype.tk_double: "double", idltype.tk_boolean: "boolean", idltype.tk_char: "char",
    idltype.tk_octet: "octet", idltype.tk_any: "any", idltype.tk_longlong: "long long",
    idltype.tk_ulonglong: "unsigned long long", idltype.tk_objref: "Object",
}
DIRECTION = {0: "in", 1: "out", 2: "inout"}


def scoped(node) -> str:
    return "::".join(node.scopedName())


def type_text(t) -> str:
    if isinstance(t, idltype.Declared):
        return "::".join(t.scopedName())
    if isinstance(t, idltype.Sequence):
        bound = "" if not t.bound() else ",%d" % t.bound()
        return "sequence<%s%s>" % (type_text(t.seqType()), bound)
    if isinstance(t, idltype.String):
        return "string" if not t.bound() else "string<%d>" % t.bound()
    if isinstance(t, idltype.Base):
        return BASE.get(t.kind(), "base%d" % t.kind())
    return t.__class__.__name__


def members(node) -> str:
    return "; ".join("%s %s" % (type_text(m.memberType()), ",".join(d.identifier() for d in m.declarators()))
                     for m in node.members())


class Declarations(idlvisitor.AstVisitor):
    def __init__(self):
        self.lines = set()

    def visitAST(self, node):
        for decl in node.declarations():
            decl.accept(self)

    def visitModule(self, node):
        for decl in node.definitions():
            decl.accept(self)

    def visitInterface(self, node):
        name = scoped(node)
        self.lines.add("interface %s : %s" % (name, ", ".join(sorted(scoped(i) for i in node.inherits()))))
        for item in node.callables():
            if isinstance(item, idlast.Operation):
                params = ", ".join("%s %s %s" % (DIRECTION[p.direction()], type_text(p.paramType()), p.identifier())
                                   for p in item.parameters())
                self.lines.add("op %s::%s %s%s(%s) raises(%s)" % (
                    name, item.identifier(), "oneway " if item.oneway() else "", type_text(item.returnType()),
                    params, ", ".join(scoped(r) for r in item.raises())))
            else:
                for decl in item.declarators():
                    self.lines.add("attr %s::%s %s%s" % (name, decl.identifier(),
                                                          "readonly " if item.readonly() else "",
                                                          type_text(item.attrType())))
        for decl in node.declarations():
            decl.accept(self)

    def visitException(self, node):
        self.lines.add("exception %s {%s}" % (scoped(node), members(node)))

    def visitStruct(self, node):
        self.lines.add("struct %s {%s}" % (scoped(node), members(node)))

    def visitEnum(self, node):
        self.lines.add("enum %s {%s}" % (scoped(node), ", ".join(e.identifier() for e in node.enumerators())))

    def visitTypedef(self, node):
        for decl in node.declarators():
            self.lines.add("typedef %s = %s%s" % (scoped(decl), type_text(node.aliasType()),
                                                  "".join("[%d]" % s for s in decl.sizes())))

    def visitConst(self, node):
        self.lines.add("const %s = %r" % (scoped(node), node.value()))

    def visitUnion(self, node):
        self.lines.add("union %s" % scoped(node))


def run(tree, args):
    visitor = Declarations()
    tree.accept(visitor)
    for line in sorted(visitor.lines):
        print(line)
