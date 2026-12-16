"""omniidl back end: print one normalised line per IDL declaration.

Used by tests/sca_corba to compare the IDL the CORBA servants implement with a reference copy
of the SCA 4.1 IDL by structure: interface inheritance, operations (direction, type and name of
every parameter, raises clause), attributes, struct and exception members, enumerators,
constants. Typedef chains are resolved, so two spellings of the same type compare equal.

  omniidl -p tests/sca_corba/omniidl_be -b wf_signatures -I<dir> file.idl

Declarations of included files are printed too. Run by omniidl's own interpreter.
"""
from omniidl import idlast, idltype

BASE = {
    idltype.tk_void: "void", idltype.tk_short: "short", idltype.tk_long: "long",
    idltype.tk_ushort: "unsigned short", idltype.tk_ulong: "unsigned long", idltype.tk_float: "float",
    idltype.tk_double: "double", idltype.tk_boolean: "boolean", idltype.tk_char: "char",
    idltype.tk_octet: "octet", idltype.tk_any: "any", idltype.tk_longlong: "long long",
    idltype.tk_ulonglong: "unsigned long long", idltype.tk_TypeCode: "TypeCode",
}


def name(decl):
    return "::".join(decl.scopedName())


def type_text(t):
    t = t.unalias()
    if isinstance(t, idltype.Base):
        return BASE.get(t.kind(), "kind%d" % t.kind())
    if isinstance(t, idltype.String):
        return "string" if not t.bound() else "string<%d>" % t.bound()
    if isinstance(t, idltype.Sequence):
        inner = type_text(t.seqType())
        return "sequence<%s>" % inner if not t.bound() else "sequence<%s,%d>" % (inner, t.bound())
    if isinstance(t, idltype.Declared):
        return "::".join(t.scopedName())
    return "kind%d" % t.kind()


def members(decl):
    out = []
    for member in decl.members():
        for d in member.declarators():
            out.append("%s %s%s" % (type_text(member.memberType()), d.identifier(),
                                    "".join("[%d]" % n for n in d.sizes())))
    return "{ " + "; ".join(out) + " }"


def walk(decls, lines):
    for decl in decls:
        if isinstance(decl, idlast.Module):
            walk(decl.definitions(), lines)
        elif isinstance(decl, idlast.Interface):
            bases = sorted("::".join(b.fullDecl().scopedName()) if hasattr(b, "fullDecl") else name(b)
                           for b in decl.inherits())
            lines.append("interface %s : %s" % (name(decl), ", ".join(bases)))
            walk(decl.contents(), lines)
        elif isinstance(decl, idlast.Forward):
            lines.append("forward %s" % name(decl))
        elif isinstance(decl, idlast.Operation):
            params = ", ".join("%s %s %s" % (("in", "out", "inout")[p.direction()], type_text(p.paramType()),
                                             p.identifier()) for p in decl.parameters())
            raises = ", ".join(sorted(name(e) for e in decl.raises()))
            lines.append("operation %s : %s%s (%s) raises (%s)" % (
                name(decl), "oneway " if decl.oneway() else "", type_text(decl.returnType()), params, raises))
        elif isinstance(decl, idlast.Attribute):
            for d in decl.declarators():
                lines.append("attribute %s : %s%s" % (name(d), "readonly " if decl.readonly() else "",
                                                     type_text(decl.attrType())))
        elif isinstance(decl, idlast.Struct):
            lines.append("struct %s %s" % (name(decl), members(decl)))
        elif isinstance(decl, idlast.Exception):
            lines.append("exception %s %s" % (name(decl), members(decl)))
        elif isinstance(decl, idlast.Enum):
            lines.append("enum %s { %s }" % (name(decl), ", ".join(e.identifier() for e in decl.enumerators())))
        elif isinstance(decl, idlast.Typedef):
            for d in decl.declarators():
                lines.append("typedef %s = %s" % (name(d), type_text(decl.aliasType())))
        elif isinstance(decl, idlast.Const):
            lines.append("const %s : %s = %r" % (name(decl), type_text(decl.constType()), decl.value()))


def run(tree, args):
    lines = []
    walk(tree.declarations(), lines)
    for line in sorted(set(lines)):
        print(line)
