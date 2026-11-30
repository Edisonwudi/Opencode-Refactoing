package io.opencode.refactor.lineage;

import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.github.gumtreediff.gen.TreeGenerator;
import com.github.gumtreediff.gen.treesitterng.CTreeSitterNgTreeGenerator;
import com.github.gumtreediff.gen.treesitterng.CppTreeSitterNgTreeGenerator;
import com.github.gumtreediff.gen.treesitterng.JavaTreeSitterNgTreeGenerator;
import com.github.gumtreediff.gen.treesitterng.PythonTreeSitterNgTreeGenerator;
import com.github.gumtreediff.matchers.CompositeMatchers;
import com.github.gumtreediff.matchers.MappingStore;
import com.github.gumtreediff.tree.Tree;
import com.github.gumtreediff.tree.DefaultTree;
import com.github.gumtreediff.tree.TypeSet;
import com.github.gumtreediff.tree.TreeContext;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.Deque;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.treesitter.TSLanguage;
import org.treesitter.TSNode;
import org.treesitter.TSParser;
import org.treesitter.TSTree;
import org.treesitter.TreeSitterC;
import org.treesitter.TreeSitterCpp;
import org.treesitter.TreeSitterJava;
import org.treesitter.TreeSitterPython;

/** JSON-lines-free stdin/stdout adapter for declaration-level GumTree lineage. */
public final class GumTreeLineageMain {
    private static final ObjectMapper JSON = new ObjectMapper();
    private static final String RESPONSE_SCHEMA = "smell-gumtree-lineage-report/v1";

    private GumTreeLineageMain() {}

    public static void main(String[] args) throws Exception {
        Request request = JSON.readValue(System.in, Request.class);
        JSON.writeValue(System.out, evaluate(request));
    }

    private static Response evaluate(Request request) {
        if (!"smell-gumtree-lineage-request/v1".equals(request.schema)) {
            return Response.invalid("request_schema_invalid");
        }
        Language language;
        try {
            language = Language.of(request.language);
        } catch (IllegalArgumentException error) {
            return Response.invalid("language_unsupported");
        }
        if (request.baseline == null || request.target == null) {
            return Response.invalid("baseline_target_missing");
        }

        ParseState baseline = parse(language, request.baseline.source);
        if (!baseline.valid) {
            return Response.invalid("baseline_" + baseline.error);
        }
        List<Tree> sourceTargets = declarationsAt(
                baseline.context.getRoot(),
                language,
                request.baseline.source,
                request.target.beginLine,
                request.target.endLine);
        if (sourceTargets.size() != 1) {
            return Response.invalid(
                    sourceTargets.isEmpty()
                            ? "baseline_target_not_found"
                            : "baseline_target_ambiguous");
        }
        Tree sourceTarget = sourceTargets.get(0);

        // Match both sides of the explicit scope together. Existing receiver
        // methods then have their own baseline nodes instead of competing with
        // a moved method for common statements and identifiers.
        MappingStore scopedStore = null;
        Map<String, ParseState> scopedCurrent = new LinkedHashMap<>();
        Tree baselineRoot = baseline.context.getRoot();
        if (!request.baselinePeers.isEmpty()) {
            Tree before = new DefaultTree(TypeSet.type("lineage_scope"));
            Tree after = new DefaultTree(TypeSet.type("lineage_scope"));
            before.addChild(baselineRoot);
            for (SourceFile peer : request.baselinePeers) {
                ParseState parsed = parse(language, peer.source);
                if (!parsed.valid) return Response.invalid("baseline_" + parsed.error, peer.path);
                before.addChild(parsed.context.getRoot());
            }
            for (SourceFile current : request.current) {
                ParseState parsed = parse(language, current.source);
                if (!parsed.valid) return Response.invalid("current_" + parsed.error, current.path);
                scopedCurrent.put(current.path, parsed);
                after.addChild(parsed.context.getRoot());
            }
            scopedStore = new CompositeMatchers.SimpleGumtree().match(before, after);
            baselineRoot = before;
        }
        List<MappingReport> mappings = new ArrayList<>();
        for (SourceFile current : request.current == null ? List.<SourceFile>of() : request.current) {
            ParseState destination = scopedStore == null ? parse(language, current.source) : scopedCurrent.get(current.path);
            if (!destination.valid) {
                return Response.invalid("current_" + destination.error, current.path);
            }
            MappingStore store = scopedStore == null ? new CompositeMatchers.SimpleGumtree().match(
                    baselineRoot, destination.context.getRoot()) : scopedStore;
            Tree mapped = declarationAncestor(store.getDstForSrc(sourceTarget), language);
            if (mapped != null && scopedStore != null
                    && !inside(mapped, destination.context.getRoot())) continue;
            if (mapped == null) {
                if (isomorphicBaselinePeerMapped(
                        baselineRoot,
                        sourceTarget,
                        store,
                        language)) {
                    return Response.unresolved("isomorphic_baseline_peer_mapping");
                }
                continue;
            }
            if (unmappedIsomorphicBaselinePeer(
                    baselineRoot,
                    sourceTarget,
                    store,
                    language)) {
                return Response.unresolved("isomorphic_baseline_peer_mapping");
            }

            Set<String> descendants = new LinkedHashSet<>();
            // Split/extract evidence is about implementation lineage. Signature
            // nodes commonly move into a newly introduced parameter-object
            // constructor; treating that as a second method successor rejects
            // an ordinary signature migration even when the original body has
            // one clear mapped declaration.
            Tree sourceBody = directChild(sourceTarget, Set.of("block", "compound_statement"));
            Iterable<Tree> implementationNodes = sourceBody == null
                    ? sourceTarget.preOrder()
                    : sourceBody.preOrder();
            for (Tree sourceNode : implementationNodes) {
                Tree destinationNode = store.getDstForSrc(sourceNode);
                Tree declaration = declarationAncestor(destinationNode, language);
                if (declaration != null) {
                    if (scopedStore == null) {
                        descendants.add(declarationKey(current.path, current.source, declaration));
                    } else {
                        for (SourceFile file : request.current) {
                            if (inside(declaration, scopedCurrent.get(file.path).context.getRoot())) {
                                descendants.add(declarationKey(file.path, file.source, declaration));
                                break;
                            }
                        }
                    }
                }
            }

            List<String> identicalInserted = new ArrayList<>();
            // A forest can map the source to only one copy. Check unmapped
            // copies across the same explicit scope, not just the chosen file.
            for (SourceFile file : scopedStore == null ? List.of(current) : request.current) {
                Tree fileRoot = scopedStore == null ? destination.context.getRoot()
                        : scopedCurrent.get(file.path).context.getRoot();
                for (Tree declaration : declarations(fileRoot, language)) {
                    if (declaration == mapped || store.getSrcForDst(declaration) != null) {
                        continue;
                    }
                    if (sameDeclarationPayload(mapped, declaration)) {
                        identicalInserted.add(declarationKey(file.path, file.source, declaration));
                    }
                }
            }
            identicalInserted.sort(String::compareTo);
            mappings.add(MappingReport.of(
                    current.path,
                    current.source,
                    mapped,
                    descendants,
                    identicalInserted));
        }
        mappings.sort(Comparator
                .comparing((MappingReport item) -> item.path)
                .thenComparingInt(item -> item.beginLine)
                .thenComparingInt(item -> item.endLine));
        return new Response(RESPONSE_SCHEMA, true, "", "", "", mappings,
                scopedStore == null ? "single-baseline" : "paired-scope");
    }

    private static ParseState parse(Language language, String source) {
        String text = source == null ? "" : source;
        try (TSParser parser = new TSParser()) {
            parser.setLanguage(language.tsLanguage);
            try (TSTree tree = parser.parseString(null, text)) {
                String issue = syntaxIssue(tree.getRootNode());
                if (!issue.isEmpty()) {
                    return ParseState.invalid(issue);
                }
            }
            TreeContext context = language.generator.generateFrom().string(text);
            if (context.getRoot() == null) {
                return ParseState.invalid("tree_missing");
            }
            return new ParseState(true, "", context);
        } catch (IOException | RuntimeException error) {
            return ParseState.invalid("parse_failed");
        }
    }

    private static String syntaxIssue(TSNode root) {
        if (root == null || root.isNull()) {
            return "tree_missing";
        }
        Deque<TSNode> pending = new ArrayDeque<>();
        pending.push(root);
        while (!pending.isEmpty()) {
            TSNode node = pending.pop();
            if (node.isMissing()) {
                return "missing_node";
            }
            if (node.isError()) {
                return "error_node";
            }
            for (int index = node.getChildCount() - 1; index >= 0; index--) {
                pending.push(node.getChild(index));
            }
        }
        return root.hasError() ? "syntax_error" : "";
    }

    private static List<Tree> declarationsAt(
            Tree root,
            Language language,
            String source,
            int beginLine,
            int endLine) {
        List<Tree> exact = new ArrayList<>();
        List<Tree> enclosing = new ArrayList<>();
        for (Tree declaration : declarations(root, language)) {
            int begin = lineAt(source, declaration.getPos());
            int end = lineAt(source, Math.max(declaration.getPos(), declaration.getEndPos() - 1));
            if (begin == beginLine && end == endLine) {
                exact.add(declaration);
            } else if (begin <= beginLine && endLine <= end) {
                enclosing.add(declaration);
            }
        }
        if (!exact.isEmpty()) {
            return exact;
        }
        enclosing.sort(Comparator.comparingInt(Tree::getLength));
        if (enclosing.size() >= 2 && enclosing.get(0).getLength() == enclosing.get(1).getLength()) {
            return enclosing;
        }
        return enclosing.isEmpty() ? List.of() : List.of(enclosing.get(0));
    }

    private static List<Tree> declarations(Tree root, Language language) {
        List<Tree> result = new ArrayList<>();
        for (Tree node : root.preOrder()) {
            if (language.declarationTypes.contains(node.getType().name)) {
                result.add(node);
            }
        }
        return result;
    }

    private static Tree declarationAncestor(Tree node, Language language) {
        Tree current = node;
        while (current != null) {
            if (language.declarationTypes.contains(current.getType().name)) {
                return current;
            }
            current = current.getParent();
        }
        return null;
    }

    private static boolean sameDeclarationPayload(Tree first, Tree second) {
        if (!first.hasSameType(second)) {
            return false;
        }
        Tree firstParameters = directChild(first, Set.of("formal_parameters", "parameters", "parameter_list"));
        Tree secondParameters = directChild(second, Set.of("formal_parameters", "parameters", "parameter_list"));
        Tree firstBody = directChild(first, Set.of("block", "compound_statement"));
        Tree secondBody = directChild(second, Set.of("block", "compound_statement"));
        return firstParameters != null
                && secondParameters != null
                && firstBody != null
                && secondBody != null
                && firstParameters.isIsomorphicTo(secondParameters)
                && firstBody.isIsomorphicTo(secondBody);
    }

    private static boolean isomorphicBaselinePeerMapped(
            Tree baselineRoot,
            Tree sourceTarget,
            MappingStore store,
            Language language) {
        for (Tree peer : declarations(baselineRoot, language)) {
            if (peer == sourceTarget || !sameDeclarationPayload(sourceTarget, peer)) {
                continue;
            }
            if (declarationAncestor(store.getDstForSrc(peer), language) != null) {
                return true;
            }
        }
        return false;
    }

    private static boolean unmappedIsomorphicBaselinePeer(
            Tree baselineRoot,
            Tree sourceTarget,
            MappingStore store,
            Language language) {
        for (Tree peer : declarations(baselineRoot, language)) {
            if (peer == sourceTarget || !sameDeclarationPayload(sourceTarget, peer)) {
                continue;
            }
            if (declarationAncestor(store.getDstForSrc(peer), language) == null) {
                return true;
            }
        }
        return false;
    }

    private static Tree directChild(Tree parent, Set<String> types) {
        for (Tree child : parent.getChildren()) {
            if (types.contains(child.getType().name)) {
                return child;
            }
        }
        return null;
    }

    private static String declarationKey(String path, String source, Tree declaration) {
        int begin = lineAt(source, declaration.getPos());
        int end = lineAt(source, Math.max(declaration.getPos(), declaration.getEndPos() - 1));
        return path + ":" + begin + ":" + end;
    }

    private static int lineAt(String source, int rawOffset) {
        int offset = Math.max(0, Math.min(rawOffset, source.length()));
        int line = 1;
        for (int index = 0; index < offset; index++) {
            if (source.charAt(index) == '\n') {
                line++;
            }
        }
        return line;
    }

    private enum Language {
        JAVA(
                new TreeSitterJava(),
                new JavaTreeSitterNgTreeGenerator(),
                Set.of("method_declaration", "constructor_declaration")),
        PYTHON(
                new TreeSitterPython(),
                new PythonTreeSitterNgTreeGenerator(),
                Set.of("function_definition")),
        C(
                new TreeSitterC(),
                new CTreeSitterNgTreeGenerator(),
                Set.of("function_definition")),
        CPP(
                new TreeSitterCpp(),
                new CppTreeSitterNgTreeGenerator(),
                Set.of("function_definition"));

        final TSLanguage tsLanguage;
        final TreeGenerator generator;
        final Set<String> declarationTypes;

        Language(TSLanguage tsLanguage, TreeGenerator generator, Set<String> declarationTypes) {
            this.tsLanguage = tsLanguage;
            this.generator = generator;
            this.declarationTypes = declarationTypes;
        }

        static Language of(String value) {
            return switch (value == null ? "" : value.trim().toLowerCase()) {
                case "java" -> JAVA;
                case "python" -> PYTHON;
                case "c" -> C;
                case "cpp", "c++" -> CPP;
                default -> throw new IllegalArgumentException("unsupported language");
            };
        }
    }

    private static boolean inside(Tree node, Tree root) {
        for (Tree current = node; current != null; current = current.getParent()) {
            if (current == root) return true;
        }
        return false;
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public static final class Request {
        public String schema;
        public String language;
        public SourceFile baseline;
        public List<SourceFile> baselinePeers = List.of();
        public List<SourceFile> current = List.of();
        public Target target;
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public static final class SourceFile {
        public String path = "";
        public String source = "";
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public static final class Target {
        public int beginLine;
        public int endLine;
    }

    public record Response(
            String schema,
            boolean valid,
            String error,
            String errorPath,
            String unresolvedReason,
            List<MappingReport> mappings,
            String matchingScope) {
        static Response invalid(String error) {
            return invalid(error, "");
        }

        static Response invalid(String error, String path) {
            return new Response(RESPONSE_SCHEMA, false, error, path, "", List.of(), "");
        }

        static Response unresolved(String reason) {
            return new Response(RESPONSE_SCHEMA, true, "", "", reason, List.of(), "");
        }
    }

    public record MappingReport(
            String path,
            int beginLine,
            int endLine,
            String nodeType,
            List<String> descendantDeclarations,
            List<String> identicalInsertedDeclarations) {
        static MappingReport of(
                String path,
                String source,
                Tree declaration,
                Set<String> descendants,
                List<String> identicalInserted) {
            int begin = lineAt(source, declaration.getPos());
            int end = lineAt(source, Math.max(declaration.getPos(), declaration.getEndPos() - 1));
            return new MappingReport(
                    path,
                    begin,
                    end,
                    declaration.getType().name,
                    descendants.stream().sorted().toList(),
                    List.copyOf(identicalInserted));
        }
    }

    private record ParseState(boolean valid, String error, TreeContext context) {
        static ParseState invalid(String error) {
            return new ParseState(false, error, null);
        }
    }
}
