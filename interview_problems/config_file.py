# Your team's config files use three kinds of grouping symbols: (), [], and {}. A file is valid only if every opening symbol is 
# closed by the same kind of symbol, in the right order. Given a string containing only these characters, return whether it's valid.

# "{[()()]}"   →   true
# "{[(])}"     →   false
# "(("         →   false

def config_validate(config):
    bracket_map = {")" : "(", "]": "[", "}": "{"}
    stack = []
    for c in config:
        if c in bracket_map:
            if stack and stack[-1] == bracket_map[c]:
                stack.pop()
            else:
                return False
        else:
            stack.append(c)
    return True if not stack else False

print(config_validate("{[()()]}"))
print(config_validate("{[(])}"))
print(config_validate("(("))