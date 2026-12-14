import com.intellij.core.CoreApplicationEnvironment;
import com.intellij.core.CoreProjectEnvironment;
import com.intellij.openapi.util.Disposer;
import com.intellij.psi.PsiElement;
import com.intellij.psi.PsiErrorElement;
import com.intellij.psi.util.PsiTreeUtil;
import org.jetbrains.kotlin.parsing.KotlinParserDefinition;
import org.jetbrains.kotlin.psi.KtClass;
import org.jetbrains.kotlin.psi.KtClassOrObject;
import org.jetbrains.kotlin.psi.KtDeclaration;
import org.jetbrains.kotlin.psi.KtEnumEntry;
import org.jetbrains.kotlin.psi.KtNamedFunction;
import org.jetbrains.kotlin.psi.KtObjectDeclaration;
import org.jetbrains.kotlin.psi.KtProperty;
import org.jetbrains.kotlin.psi.KtPsiFactory;
import org.jetbrains.kotlin.psi.KtSecondaryConstructor;
import org.jetbrains.kotlin.psi.KtTypeAlias;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.util.Base64;

class KotlinSyntax {
    private int unindexed;
    private static int indexed;

    private String add(PsiElement element, String parent, String local, String kind) {
        if (local == null || local.isEmpty()) {
            unindexed++;
            return parent;
        }
        var name = parent.isEmpty() ? local : parent + "." + local;
        if (++indexed > 4000 || name.getBytes(StandardCharsets.UTF_8).length > 512) {
            throw new IllegalStateException("Syntax outline limit exceeded");
        }
        var range = element.getTextRange();
        var key = Base64.getEncoder().encodeToString(name.getBytes(StandardCharsets.UTF_8));
        System.out.printf("entry\t%s\t%s\t%d\t%d%n", key, kind, range.getStartOffset(), range.getEndOffset());
        return name;
    }

    private void visit(KtDeclaration declaration, String parent) {
        if (declaration instanceof KtEnumEntry entry) {
            add(entry, parent, entry.getName(), "enum member");
        } else if (declaration instanceof KtClassOrObject type) {
            String name = type.getName();
            if (name == null && type instanceof KtObjectDeclaration object && object.isCompanion()) {
                name = "Companion";
            }
            String kind = type instanceof KtObjectDeclaration ? "object"
                : type instanceof KtClass klass && klass.isInterface() ? "interface" : "class";
            var qualified = add(type, parent, name, kind);
            var constructor = type.getPrimaryConstructor();
            if (constructor != null && constructor.getTextLength() > 0) {
                add(constructor, qualified, "constructor", "constructor");
                for (var parameter : constructor.getValueParameters()) {
                    if (parameter.hasValOrVar()) add(parameter, qualified, parameter.getName(), "property");
                }
            }
            for (var child : type.getDeclarations()) visit(child, qualified);
        } else if (declaration instanceof KtNamedFunction func) {
            add(func, parent, func.getName(), "function");
        } else if (declaration instanceof KtSecondaryConstructor constructor) {
            add(constructor, parent, "constructor", "constructor");
        } else if (declaration instanceof KtProperty property) {
            add(property, parent, property.getName(), "property");
        } else if (declaration instanceof KtTypeAlias alias) {
            add(alias, parent, alias.getName(), "type alias");
        } else {
            unindexed++;
        }
    }

    private void parse(KtPsiFactory factory, String text) {
        var file = factory.createFile("Source.kt", text);
        if (!text.equals(file.getText())) throw new IllegalArgumentException("Source offset mapping changed");
        var error = PsiTreeUtil.findChildOfType(file, PsiErrorElement.class);
        if (error != null) {
            long line = 1 + text.substring(0, error.getTextOffset()).chars().filter(x -> x == '\n').count();
            System.out.printf("error\t%d%n", line);
            return;
        }
        String namespace = file.getPackageFqName().asString();
        if (!namespace.isEmpty()) add(file.getPackageDirective(), "", namespace, "package");
        for (var declaration : file.getDeclarations()) visit(declaration, namespace);
        System.out.printf("file\t%d%n", unindexed);
    }

    public static void main(String[] args) throws Exception {
        var disposable = Disposer.newDisposable();
        try (var input = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8))) {
            var application = new CoreApplicationEnvironment(disposable);
            application.registerParserDefinition(new KotlinParserDefinition());
            var project = new CoreProjectEnvironment(disposable, application).getProject();
            var factory = new KtPsiFactory(project, false);
            for (String line; (line = input.readLine()) != null;) {
                var text = new String(Base64.getDecoder().decode(line), StandardCharsets.UTF_8);
                new KotlinSyntax().parse(factory, text);
            }
        } finally {
            Disposer.dispose(disposable);
        }
    }
}
