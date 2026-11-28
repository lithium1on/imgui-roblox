local package = {}
local builds = script:WaitForChild("Builds")
local addons = script:WaitForChild("Addons")

local function loadNamedModule(folder, name)
	assert(type(name) == "string", "[ImGui] expected a module name")
	local module = folder:FindFirstChild(name)
	if module == nil or not module:IsA("ModuleScript") then
		error(string.format("[ImGui] %q is not in %s", name, folder.Name), 3)
	end
	return require(module)
end

function package:GetBuild(name)
	return loadNamedModule(builds, name)
end

function package:GetAddon(name)
	return loadNamedModule(addons, name)
end

-- Keep the original Studio quick start working for callers that use the package as a build.
return setmetatable(package, {
	__index = function(_, key)
		return package:GetBuild("DockingDebug")[key]
	end,
	__newindex = function(_, key, value)
		package:GetBuild("DockingDebug")[key] = value
	end,
})
