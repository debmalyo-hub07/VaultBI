import { createRequire } from "node:module";

const require = createRequire(import.meta.url);

/** @type {import('jest').Config} */
const config = {
  testEnvironment: require.resolve("jest-environment-jsdom"),
  setupFilesAfterEnv: ["<rootDir>/src/test/setup.ts"],
  moduleNameMapper: {
    "^@/(.*)$": "<rootDir>/src/$1",
  },
  transform: {
    "^.+\\.tsx?$": [
      require.resolve("ts-jest"),
      {
        tsconfig: {
          jsx: "react-jsx",
        },
      },
    ],
  },
};

export default config;
