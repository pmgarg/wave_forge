from omniidl import idlast, idlvisitor
class V(idlvisitor.AstVisitor):
    def visitAST(self, n):
        for d in n.declarations(): d.accept(self)
    def visitModule(self, n):
        for d in n.definitions(): d.accept(self)
    def visitInterface(self, n):
        print("interface", n.repoId(), "inherits", [i.repoId() for i in n.inherits()])
        for c in n.callables():
            if isinstance(c, idlast.Operation):
                print("   op", c.identifier(), "oneway" if c.oneway() else "", [ (p.direction(), p.identifier()) for p in c.parameters()], "raises", [r.repoId() for r in c.raises()])
            else:
                print("   attr", [d.identifier() for d in c.declarators()], "readonly" if c.readonly() else "")
        for d in n.declarations(): d.accept(self)
    def visitException(self, n): print("   exception", n.repoId(), [(m.memberType().__class__.__name__, [d.identifier() for d in m.declarators()]) for m in n.members()])
    def visitStruct(self, n): print("   struct", n.repoId(), [[d.identifier() for d in m.declarators()] for m in n.members()])
    def visitEnum(self, n): print("   enum", n.repoId(), len(n.enumerators()), [e.identifier() for e in n.enumerators()])
    def visitTypedef(self, n): print("   typedef", [d.repoId() for d in n.declarators()])
def run(tree, args): tree.accept(V())
