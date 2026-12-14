"use strict";

const fs = require("node:fs");
const ts = require(process.argv[2]);
const input = JSON.parse(fs.readFileSync(0, "utf8"));
let declarationCount = 0;

function parse({file, text}) {
    const source = ts.createSourceFile(file, text, ts.ScriptTarget.Latest, true);
    if (source.parseDiagnostics.length) {
        const first = source.parseDiagnostics[0];
        return {error_line: source.getLineAndCharacterOfPosition(first.start ?? 0).line + 1};
    }

    const entries = [];
    let unindexed = 0;
    function add(node, parent, kind, name = node.name, span = node) {
        let local;
        if (typeof name === "string") {
            local = name;
        } else if (name && (ts.isIdentifier(name) || ts.isPrivateIdentifier(name)
                            || ts.isStringLiteral(name) || ts.isNumericLiteral(name))) {
            local = name.getText(source);
        }
        if (!local) {
            unindexed++;
            return parent;
        }
        const qualified = parent ? parent + "." + local : local;
        if (++declarationCount > 4000 || Buffer.byteLength(qualified) > 512) {
            throw new RangeError("Syntax outline limit exceeded");
        }
        entries.push([qualified, kind, span.getStart(source), span.getEnd()]);
        return qualified;
    }

    function visit(node, parent) {
        if (ts.isClassDeclaration(node) || ts.isInterfaceDeclaration(node) || ts.isEnumDeclaration(node)) {
            const kind = ts.isClassDeclaration(node) ? "class" :
                ts.isInterfaceDeclaration(node) ? "interface" : "enum";
            const name = add(node, parent, kind, node.name ??
                (node.modifiers?.some(modifier => modifier.kind === ts.SyntaxKind.DefaultKeyword) ? "default" : null));
            node.members.forEach(child => visit(child, name));
        } else if (ts.isModuleDeclaration(node)) {
            const name = add(node, parent, "module");
            if (node.body && ts.isModuleBlock(node.body)) {
                node.body.statements.forEach(child => visit(child, name));
            } else if (node.body) {
                visit(node.body, name);
            }
        } else if (ts.isFunctionDeclaration(node)) {
            add(node, parent, "function", node.name ??
                (node.modifiers?.some(modifier => modifier.kind === ts.SyntaxKind.DefaultKeyword) ? "default" : null));
        } else if (ts.isConstructorDeclaration(node) || ts.isConstructSignatureDeclaration(node)) {
            add(node, parent, "constructor", "constructor");
        } else if (ts.isMethodDeclaration(node) || ts.isMethodSignature(node)) {
            add(node, parent, "method");
        } else if (ts.isGetAccessorDeclaration(node) || ts.isSetAccessorDeclaration(node)) {
            add(node, parent, ts.isGetAccessorDeclaration(node) ? "getter" : "setter");
        } else if (ts.isPropertyDeclaration(node) || ts.isPropertySignature(node)) {
            add(node, parent, "property");
        } else if (ts.isEnumMember(node)) {
            add(node, parent, "enum member");
        } else if (ts.isTypeAliasDeclaration(node)) {
            const name = add(node, parent, "type");
            if (ts.isTypeLiteralNode(node.type)) {
                node.type.members.forEach(child => visit(child, name));
            }
        } else if (ts.isVariableStatement(node)) {
            for (const declaration of node.declarationList.declarations) {
                const value = declaration.initializer;
                const kind = value && (ts.isArrowFunction(value) || ts.isFunctionExpression(value))
                    ? "function binding" : "variable";
                add(declaration, parent, kind, declaration.name, node);
            }
        } else if (ts.isCallSignatureDeclaration(node) || ts.isIndexSignatureDeclaration(node)) {
            unindexed++;
        }
    }

    source.statements.forEach(node => visit(node, ""));
    return {entries, unindexed};
}

process.stdout.write(JSON.stringify(input.map(parse)));
