import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";

afterEach(cleanup);

// jsdom n'implémente pas le défilement que le routeur déclenche à chaque navigation.
window.scrollTo = () => {};
