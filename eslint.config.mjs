import { defineConfig } from 'eslint/config';
import babelParser from '@babel/eslint-parser';
import pluginVue from 'eslint-plugin-vue';
import unusedImports from 'eslint-plugin-unused-imports';
import prettierFlat from 'eslint-config-prettier/flat';

// Babel's scope analysis skips annotations on bindings and function returns. Mark only
// references in type position, never the declaration or a property name in a type literal.
const typeReferences = {
    create({ sourceCode }) {
        function mark(name) {
            while (name?.type === 'TSQualifiedName') name = name.left;
            if (name?.type === 'Identifier') sourceCode.markVariableAsUsed(name.name, name);
        }
        return {
            TSTypeReference(node) { mark(node.typeName); },
            TSTypeQuery(node) { mark(node.exprName); },
            TSInterfaceHeritage(node) { mark(node.expression); },
            TSClassImplements(node) { mark(node.expression); },
        };
    },
};

export default defineConfig(
    { ignores: ['**/dist/**', '**/node_modules/**', '**/vendor/**'] },
    pluginVue.configs['flat/recommended'],
    {
        files: ['**/*.vue'],
        languageOptions: {
            parserOptions: {
                parser: babelParser,
                requireConfigFile: false,
                babelOptions: { babelrc: false, configFile: false, parserOpts: { plugins: ['typescript'] } },
            },
        },
    },

    {
        name: 'tldrack/vue',
        files: ['**/*.vue'],
        plugins: {
            'unused-imports': unusedImports,
            sfc: { rules: { 'type-references': typeReferences } },
        },
        rules: {
            'sfc/type-references': 'error',
            'unused-imports/no-unused-imports': 'error',
            'unused-imports/no-unused-vars': [
                'warn',
                { vars: 'all', varsIgnorePattern: '^_', args: 'after-used', argsIgnorePattern: '^_' },
            ],

            // The rack passes these props through public component and host APIs.
            'vue/prop-name-casing': ['error', 'snake_case'],
            'vue/multi-word-component-names': 'off',
            'vue/attributes-order': 'off',
            'vue/max-attributes-per-line': 'off',
            'vue/singleline-html-element-content-newline': 'off',
            'vue/html-self-closing': 'off',
            'vue/html-indent': 'off',
            'vue/html-closing-bracket-newline': 'off',
        },
    },

    prettierFlat
);
