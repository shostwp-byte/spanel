import globals from "globals";
import pluginJs from "@eslint/js";
import pluginReactConfig from "eslint-plugin-react/configs/recommended.js";

export default [
  { ignores: ["dist/**", "node_modules/**", "coverage/**"] },
  {
    files: ["**/*.{js,jsx}"],
    languageOptions: {
      ecmaVersion: "latest",
      sourceType: "module",
      parserOptions: { ecmaFeatures: { jsx: true } },
      globals: { ...globals.browser, ...globals.node },
    },
  },
  {
    ...pluginJs.configs.recommended,
    files: ["**/*.{js,jsx}"],
  },
  {
    ...pluginReactConfig,
    files: ["**/*.{js,jsx}"],
  },
  {
    files: ["**/*.{js,jsx}"],
    settings: {
      react: {
        version: "detect"
      }
    },
    rules: {
      "react/prop-types": "off",
      "react/react-in-jsx-scope": "off",
      "react/no-unescaped-entities": "off",
      "no-empty": ["error", { "allowEmptyCatch": true }],
      "no-unused-vars": "warn",
      "no-undef": "error",
      "no-restricted-globals": ["error", "alert", "confirm", "prompt"]
    }
  }
];
