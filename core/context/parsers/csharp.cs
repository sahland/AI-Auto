using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;

static class ContextSyntax
{
    static int declarationCount;
    static object Parse(JsonElement input)
    {
        var tree = CSharpSyntaxTree.ParseText(input.GetProperty("text").GetString());
        var error = tree.GetDiagnostics().FirstOrDefault(d => d.Severity == DiagnosticSeverity.Error);
        if (error != null)
            return new { error_line = error.Location.GetLineSpan().StartLinePosition.Line + 1 };

        var root = (CompilationUnitSyntax)tree.GetRoot();
        if (root.DescendantTrivia(descendIntoTrivia: true).Any(trivia => trivia.IsKind(SyntaxKind.IfDirectiveTrivia)))
            return new { unsupported = "conditional_preprocessor" };

        var entries = new List<object[]>();
        int unindexed = 0;
        string Add(SyntaxNode node, string parent, string kind, string local)
        {
            string name = parent.Length == 0 ? local : parent + "." + local;
            if (++declarationCount > 4000 || System.Text.Encoding.UTF8.GetByteCount(name) > 512)
                throw new InvalidOperationException("Syntax outline limit exceeded");
            entries.Add(new object[] { name, kind, node.SpanStart, node.Span.End });
            return name;
        }
        void Visit(MemberDeclarationSyntax member, string parent)
        {
            switch (member)
            {
                case BaseNamespaceDeclarationSyntax space:
                    var namespaceName = Add(space, parent, "namespace", space.Name.ToString());
                    foreach (var child in space.Members) Visit(child, namespaceName);
                    break;
                case TypeDeclarationSyntax type:
                    var kind = type is RecordDeclarationSyntax ? "record" : type.Keyword.ValueText;
                    var typeName = Add(type, parent, kind, type.Identifier.Text);
                    foreach (var child in type.Members) Visit(child, typeName);
                    break;
                case EnumDeclarationSyntax enumType:
                    var enumName = Add(enumType, parent, "enum", enumType.Identifier.Text);
                    foreach (var child in enumType.Members) Add(child, enumName, "enum member", child.Identifier.Text);
                    break;
                case DelegateDeclarationSyntax decl:
                    Add(decl, parent, "delegate", decl.Identifier.Text);
                    break;
                case ConstructorDeclarationSyntax constructor:
                    Add(constructor, parent, "constructor", "constructor");
                    break;
                case MethodDeclarationSyntax method:
                    Add(method, parent, "method", (method.ExplicitInterfaceSpecifier?.ToString() ?? "") + method.Identifier.Text);
                    break;
                case PropertyDeclarationSyntax property:
                    Add(property, parent, "property", (property.ExplicitInterfaceSpecifier?.ToString() ?? "") + property.Identifier.Text);
                    break;
                case EventDeclarationSyntax ev:
                    Add(ev, parent, "event", ev.Identifier.Text);
                    break;
                case BaseFieldDeclarationSyntax field:
                    foreach (var variable in field.Declaration.Variables)
                        Add(field, parent, field is EventFieldDeclarationSyntax ? "event" : "field", variable.Identifier.Text);
                    break;
                default:
                    unindexed++;
                    break;
            }
        }
        foreach (var member in root.Members) Visit(member, "");
        return new { entries, unindexed };
    }

    static void Main()
    {
        using var document = JsonDocument.Parse(Console.OpenStandardInput());
        Console.Write(JsonSerializer.Serialize(document.RootElement.EnumerateArray().Select(Parse).ToArray()));
    }
}
